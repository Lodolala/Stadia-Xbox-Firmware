#include "stadia_xinput.h"

enum {
    STADIA_INPUT_REPORT = 3,
    STADIA_RUMBLE_REPORT = 5,
    STADIA_GUIDE_MASK = 0x10,
    STADIA_X_MASK = 0x10,
    STADIA_HAT_UP = 0,
    STADIA_HAT_DOWN = 4,
    STADIA_HAT_NEUTRAL = 8,
};

// In high-speed USB the interval is exponent-encoded in microframes.
const StadiaReportRate stadia_report_rates[STADIA_RATE_COUNT] = {
    {4, 6, 4, 38},  // 250 Hz
    {2, 5, 2, 82},  // 500 Hz
    {1, 4, 1, 145}, // 1000 Hz
};

// The retail controller reports no stick travel at all inside 15 counts
// (15/128, ~12%) of deflection. Two independent implementations measure the same
// onset, so that region carries no usable data and cannot be recovered -- only
// reshaped. Encoding each axis on its own also makes the dead region *square*,
// so a diagonal push needs 15*sqrt(2) ~= 21 counts to escape while an
// axis-aligned push escapes at 15 (the "cross-shaped" dead zone), and the
// transfer curve then jumps straight to 11.8% of full scale at the boundary.
//
// This variant judges the pair by radius, so every direction escapes at the same
// 15 counts and the reported angle is preserved, then stretches the remaining
// travel back to full scale, which removes the jump. The target *magnitude* is
// capped rather than the factor, so the envelope is a circle: a corner reports
// 0.709 of full scale instead of 1.41, like a stock Xbox pad.
enum { STADIA_DEADZONE = 15 };

// Integer square root for n <= 32258 (the largest possible x*x + y*y here),
// so the usual "find the highest power of four" loop can be skipped.
static uint32_t isqrt32(uint32_t n)
{
    uint32_t x = 0;
    uint32_t bit = 1u << 14;
    while (bit) {
        if (n >= x + bit) {
            n -= x + bit;
            x = (x >> 1) + bit;
        } else {
            x >>= 1;
        }
        bit >>= 2;
    }
    return x;
}

// One stick, packed as (X << 16) | (uint16)Y, in XUSB convention: X right,
// Y up.
//
// The Bluetooth Series report used to encode its own linear map of the raw axes,
// so it kept the 11.8% jump no matter what the wired path did. Both links now go
// through this function, which is why the two can no longer drift apart.
static uint32_t stick_pair(uint8_t raw_x, uint8_t raw_y)
{
    int x = (raw_x ? raw_x : 1) - 128;
    int y = (raw_y ? raw_y : 1) - 128;

    uint32_t r2 = (uint32_t)(x * x + y * y);
    if (r2 <= (uint32_t)(STADIA_DEADZONE * STADIA_DEADZONE)) {
        x = 0;
        y = 0;
    } else {
        // Radial dead zone, then stretch the remaining travel back to full scale.
        // Capping the target *magnitude* (not the factor) turns the square
        // envelope into a circle, so a corner no longer reports 1.41x; the angle
        // through the whole range is untouched.
        uint32_t r = isqrt32(r2);
        int m = (int)((r - STADIA_DEADZONE) * 293u);
        if (m > 32766) m = 32766;
        int s = m / (int)r;
        x = x * s;
        y = y * s;
    }

    return ((uint32_t)(uint16_t)x << 16) | (uint16_t)(-y);
}

static void put_word(uint8_t *out, uint16_t word)
{
    out[0] = (uint8_t)word;
    out[1] = (uint8_t)(word >> 8);
}

// Writes left X, left Y, right X, right Y as four little-endian words.
//
// bias/ flip_y let the same routine serve both links: XUSB wants signed values
// with Y upwards (bias 0, no flip), the Series report wants unsigned values
// centred on 32768 with Y downwards (bias 32768, flipped).
void stadia_stick_write(uint8_t *out, const uint8_t *hid, int bias, bool flip_y)
{
    uint32_t left = stick_pair(hid[4], hid[5]);
    uint32_t right = stick_pair(hid[6], hid[7]);

    int lx = (int)(int16_t)(left >> 16), ly = (int)(int16_t)left;
    int rx = (int)(int16_t)(right >> 16), ry = (int)(int16_t)right;
    if (flip_y) {
        ly = -ly;
        ry = -ry;
    }

    put_word(out + 0, (uint16_t)(bias + lx));
    put_word(out + 2, (uint16_t)(bias + ly));
    put_word(out + 4, (uint16_t)(bias + rx));
    put_word(out + 6, (uint16_t)(bias + ry));
}

static void encode_report(const uint8_t *hid, uint8_t *xusb)
{
    enum { UP = 1, DOWN = 2, LEFT = 4, RIGHT = 8 };
    static const uint8_t dpad[8] = {
        UP, UP | RIGHT, RIGHT, DOWN | RIGHT,
        DOWN, DOWN | LEFT, LEFT, UP | LEFT,
    };
    uint8_t hat = hid[1] & 0x0f;
    uint8_t system = hid[2];
    uint8_t buttons = hid[3];

    xusb[0] = 0;                       // XUSB message type
    xusb[1] = STADIA_XUSB_INPUT_SIZE;  // report length
    xusb[2] = (hat < sizeof dpad ? dpad[hat] : 0)
              | ((system & 0x60) >> 1)   // Menu and View
              | ((buttons & 0x01) << 6)  // Left stick click
              | (system & 0x80)          // Right stick click
#ifdef STADIA_CUSTOM_PAD_MAP
              | ((system & 0x02) << 5)   // Assistant -> left stick click
              | ((system & 0x01) << 7)   // Capture -> right stick click
#endif
              ;
    xusb[3] = ((buttons & 0x04) >> 2)    // Left bumper
              | (buttons & 0x02)         // Right bumper
              | ((system & 0x10) >> 2)  // Guide
              | ((buttons & 0x40) >> 2) // A
              | (buttons & 0x20)        // B
              | ((buttons & 0x10) << 2) // X
              | ((buttons & 0x08) << 4); // Y
    xusb[4] = hid[8];
    xusb[5] = hid[9];
    stadia_stick_write(xusb + 6, hid, 0, false);
    put_word(xusb + 14, 0);
    put_word(xusb + 16, 0);
    put_word(xusb + 18, 0);
}

bool stadia_xusb_encode_input(const uint8_t *hid, size_t size,
                              uint8_t xusb[STADIA_XUSB_INPUT_SIZE])
{
    if (size < STADIA_HID_INPUT_MIN_SIZE || hid[0] != STADIA_INPUT_REPORT) return false;
    encode_report(hid, xusb);
    return true;
}

StadiaUsbAction stadia_xinput_step(StadiaXInputMode *mode, uint8_t *hid,
                                  size_t size, uint8_t xusb[STADIA_XUSB_INPUT_SIZE])
{
    if (size < STADIA_HID_INPUT_MIN_SIZE || hid[0] != STADIA_INPUT_REPORT) {
        return STADIA_SEND_HID;
    }

    bool stadia = (hid[2] & STADIA_GUIDE_MASK) != 0;
    bool x = (hid[3] & STADIA_X_MASK) != 0;
    uint8_t hat = hid[1] & 0x0f;
    bool rate_direction = hat == STADIA_HAT_UP || hat == STADIA_HAT_DOWN;
    bool rate_chord = mode->enabled && stadia && rate_direction;
    bool switch_mode = stadia && x && !mode->chord_latched;
    bool request_rate = rate_chord && !x && !mode->chord_latched && !mode->rate_chord_latched;
    mode->chord_latched = switch_mode || (mode->chord_latched && (stadia || x));
    mode->rate_chord_latched = rate_chord && (request_rate || mode->rate_chord_latched);
    mode->guide_latched = stadia && (mode->guide_latched || mode->rate_chord_latched);
    if (mode->chord_latched) {
        hid[2] &= (uint8_t)~STADIA_GUIDE_MASK;
        hid[3] &= (uint8_t)~STADIA_X_MASK;
    }
    if (mode->guide_latched) hid[2] &= (uint8_t)~STADIA_GUIDE_MASK;
    if (mode->rate_chord_latched) hid[1] = (hid[1] & 0xf0) | STADIA_HAT_NEUTRAL;
    if (switch_mode) {
        mode->enabled = !mode->enabled;
        return STADIA_REENUMERATE_USB;
    }
    if (!mode->enabled) return STADIA_SEND_HID;

    encode_report(hid, xusb);
    if (!request_rate) return STADIA_SEND_XUSB;

    uint8_t rate = mode->rate_index;
    if (hat == STADIA_HAT_UP && rate < STADIA_RATE_COUNT - 1) ++rate;
    if (hat == STADIA_HAT_DOWN && rate > 0) --rate;
    if (rate == mode->rate_index) return STADIA_SEND_XUSB;
    mode->rate_index = rate;
    return STADIA_CHANGE_RATE;
}

bool stadia_xinput_to_hid_rumble(const uint8_t *xusb, size_t size,
                                uint8_t hid[STADIA_HID_RUMBLE_SIZE])
{
    if (size != 8 || xusb[0] != 0 || xusb[1] != 8) return false;

    hid[0] = STADIA_RUMBLE_REPORT;
    // Repeating each byte multiplies the amplitude by 257.
    hid[1] = hid[2] = xusb[3];
    hid[3] = hid[4] = xusb[4];
    return true;
}
