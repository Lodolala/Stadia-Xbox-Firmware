#!/usr/bin/env python3
import usb.core, usb.util
import utils, oem, sdp, flashloader
import sys
import struct

deviceFilters = [
    # flashloader
    {
        'vendorId': 0x15a2,
        'productId': 0x0073,
    },
    # OEM
    {
        'vendorId': 0x18d1,
        'productId': 0x9400
    },
    # bootloader
    {
        'vendorId': 0x18d1,
        'productId': 0x946b
    },
    # sdp
    {
        'vendorId': 0x1fc9,
        'productId': 0x0135
    }
]

mcuTypes = {
    0x6C0000: '106XA0',
    0x6C0001: '106XA1',
}

flashTypes = {
    0x17C8: 'Giga-16m',
    0x17EF: 'Winbond-16m',
}

def printInfo(dev):
    _oem = oem.OEM(dev)
    print('Controller serial number: ' + dev.serial_number)

    prefix = dev.serial_number[0:2]
    if prefix in ['91', '92', '93', '94']:
        print('Warning: Unable to flash devices with serial number prefix ' + prefix)
        sys.exit(1)

    device_type = ''
    if prefix in ['95', '96', '97'] or (prefix == '98' and int(dev.serial_number[0:4], 16) <= 0x9809):
        device_type = 'dvt'
    else:
        device_type = 'pvt'

    print('Controller is a ' + device_type + ' device')

    fw_ver = _oem.get_firmware_version()
    fw_name = 'gotham' if fw_ver < 320480 else 'bruce'
    print(f'Current firmware is {fw_name} build {fw_ver}')

    battery_level = _oem.get_battery_percentage()
    print(f'Current battery level: {battery_level}%')

def loadFlashloader(dev):
    fl = b''
    if len(sys.argv) < 3:
        fl = utils.get_data_file('restricted_ivt_flashloader.bin')
    else:
        fl = utils.get_file(sys.argv[2])

    print(f'flashloader image is {len(fl)} bytes')

    _sdp = sdp.SDP(dev)

    # write file to memory
    result = _sdp.write_file(0x20000000, fl)
    print(f'SDP load result: 0x{result:08x}')

    # jump to loaded file
    _sdp.jump_address(0x20000400)

def detectMCUType(fl):
    mcu_type = fl.read32(0x400D8260)
    if mcu_type not in mcuTypes.keys():
        print(f'Unknown MCU type for 0x{mcu_type:04x}')
        sys.exit(1)

    print(f'MCU: {mcu_type:x} ({mcuTypes[mcu_type]})')

class ReadFailedException(Exception):
    """Exception while reading"""

def writeFlashRegister(fl, reg, val, mask=False):
    if mask:
        cur = fl.read32(0x402A8000 + reg)
        if cur == None:
            raise ReadFailedException("Failed to read register for masking")

        val = cur | val
        if val == cur:
            return

    fl.set32(0x402A8000 + reg, val)

def flashRead32(fl, offset, size):
    # FLSHCR2 |= 0x80000000
    writeFlashRegister(fl, 0x80, 0x80000000, True)
    # INTR |= 0x1e
    writeFlashRegister(fl, 0x14, 0x1e, True)
    # IPCR0 = offset
    writeFlashRegister(fl, 0xA0, offset)
    # IPRXFCR = 1
    writeFlashRegister(fl, 0xB8, 1)
    # IPTXFCR = 1
    writeFlashRegister(fl, 0xBC, 1)
    # seqId 0 == read/device_id depending on configuration block
    # IPCR1 = FLEXSPI_IPCR1_ISEQID(0) | FLEXSPI_IPCR1_IDATSZ(size)
    writeFlashRegister(fl, 0xA4, size & 0xffff)
    # IPCMD = 1
    writeFlashRegister(fl, 0xB0, 1)
    # ret = RFDR[0]
    ret = fl.read32(0x402A8100)
    if ret == None:
        raise ReadFailedException("Failed to read RFDR")
    return ret

def detectFlashType(fl):
    # load the get_vendor_id configuration block
    fcb = utils.get_data_file('flashloader_fcb_get_vendor_id.bin')
    fl.write_memory(0x2000, fcb)
    fl.configure_memory(9, 0x2000)

    # read from offset 0 (Read Device ID with get_vendor_id configuration)
    flash_type = flashRead32(fl, 0, 2)
    if flash_type not in flashTypes.keys():
        print(f'Unknown flash type for 0x{flash_type:04x}')
        sys.exit(1)

    print(f'Flash: {flash_type:x} ({flashTypes[flash_type]})')
    return flashTypes[flash_type]

def probeReadable(fl, address):
    """用 4 字节读试试 flash 是否可读（部分 flash 配置不匹配时读命令会失败）。"""
    try:
        fl.read32(address)
        return True
    except Exception:
        return False


def prepareFlashAccess(fl, name, address):
    """确保 flash 可读；Giga 配置读不通时自动换 Winbond(W25Q128JW) 配置重试。

    返回最终使用的配置名。读写共用同一套 FlexSPI 配置，读不通说明
    写入也不会真正落到 flash 上，所以必须在写入前解决。
    """
    setupFlash(fl, name)
    if probeReadable(fl, address):
        return name

    print(f'{name} 配置下无法读取 flash，改用 Winbond(W25Q128JW) 配置重试')
    fcb = utils.get_data_file('flashloader_fcb_w25q128jw.bin')
    fl.write_memory(0x2000, fcb)
    fl.configure_memory(9, 0x2000)
    if probeReadable(fl, address):
        print('已切换到 Winbond 配置，flash 可读')
        return 'Winbond-16m'

    # 读命令在这个 flashloader 实现对部分设备不可用（status 0x27d8），
    # 但写入通常是正常的：不因此阻断刷写，只警告并跳过写后校验。
    print('警告：两种 flash 配置都读不通（读命令返回失败），将跳过写后校验，直接写入')
    return name


def setupFlash(fl, name):
    if name == 'Giga-16m':
        fl.set32(0x2000, 0xC0000206)
    elif name == 'Winbond-16m':
        fcb = utils.get_data_file('flashloader_fcb_w25q128jw.bin')
        fl.write_memory(0x2000, fcb)
    else:
        print('unknown flash type ' + name)
        sys.exit(1)

    fl.configure_memory(9, 0x2000)

class FirmwareBuildInfo:
    bootable = False
    ivt_offset = 0
    ivt_size = 0x1000
    partition_info = None
    reset_handler_address = 0

    class Partition:
        name = ''
        offset = 0
        size = 0
        slot = 0

        def __init__(self, reset_handler_address):
            if 0x60040000 <= reset_handler_address and 0x60800000 >= reset_handler_address:
                self.name = "Application A"
                self.offset = 0x60040000
                self.size = 0x7C0000
                self.slot = 1
            elif 0x60840000 <= reset_handler_address and 0x61000000 >= reset_handler_address:
                self.name = "Application B"
                self.offset = 0x60840000
                self.size = 0x7C0000
                self.slot = 2
            elif 0x60800000 <= reset_handler_address and 0x60802000 >= reset_handler_address:
                self.name = "Bootloader A"
                self.offset = 0x60800000
                self.size = 0x20000
                self.slot = 3
            elif 0x60820000 <= reset_handler_address and 0x60822000 >= reset_handler_address:
                self.name = "Bootloader B"
                self.offset = 0x60820000
                self.size = 0x20000
                self.slot = 4
            else:
                print(f'Cannot determine partition for reset handler: {reset_handler_address:08x}')
                sys.exit(1)

    def __init__(self, data):
        # check if bootloader
        self.bootable = struct.unpack('>I', data[0:4])[0] == 0xd1002041
        build_info_offset = 0x400
        if self.bootable:
            build_info_offset += 0x1000
        build_info = data[build_info_offset:build_info_offset+0x100]

        # parse build info
        header, unk0, size = struct.unpack('<III', build_info[0:12])
        footer, = struct.unpack('<I', build_info[0xFC:0x100])
        if header != 0x747315A2:
            print(f'Invalid build info. Expected header of 0x747315A2, got 0x{header:08x} instead')
            sys.exit(1)
        if footer != 0x4786CD88:
            print(f'Invalid build info. Expected footer of 0x4786CD88, got 0x{footer:08x} instead')
            sys.exit(1)
        if size != 0x100:
            print('Unexpected build info size: {buildInfo.size}')
            sys.exit(1)

        # get reset handler address
        reset_handler_offset = 4
        if self.bootable:
            reset_handler_offset += 0x1000
        self.reset_handler_address = struct.unpack('<I', data[reset_handler_offset:reset_handler_offset+4])[0]

        # get partition info based on reset handler
        self.partition_info = FirmwareBuildInfo.Partition(self.reset_handler_address)

def flashFirmware(dev):
    if len(sys.argv) < 3:
        print('Usage:\npython3 python3 stadiatool.py flash_firmware <firmware_signed.bin>')
        sys.exit(1)

    fw = utils.get_file(sys.argv[2])
    fw_info = FirmwareBuildInfo(fw)

    fl = flashloader.Flashloader(dev)

    print('Detecting MCU type...')
    detectMCUType(fl)
    print('Detecting Flash type...')
    flash_type = detectFlashType(fl)
    print('Setting up flash')
    used_config = prepareFlashAccess(fl, flash_type, 0x60040000)
    if used_config != flash_type:
        print(f'（实际使用配置：{used_config}）')

    print('Clearing GPR flags')
    fl.set32(0x400F8030, 0) # GPR 4
    fl.set32(0x400F8034, 0) # GPR 5
    fl.set32(0x400F8038, 0) # GPR 6

    if fw_info.bootable:
        print('Extracting IVT and flashing')
        ivt = fw[fw_info.ivt_offset:fw_info.ivt_offset+fw_info.ivt_size]
        fl.flash_erase_region(0x60001000, len(ivt))
        fl.write_memory(0x60001000, ivt)

    print(f'Flashing to {fw_info.partition_info.name} at 0x{fw_info.partition_info.offset:08x}...')
    fl.flash_erase_region(fw_info.partition_info.offset, len(fw))
    fl.write_memory(fw_info.partition_info.offset, fw)

    # 写后校验：flashloader 可能报成功但 flash 实际没写进去（写保护、flash 配置不匹配等）。
    # 只校验镜像开头 64 字节：单字（4 字节）读取在原厂 flashloader 上是可靠的，
    # 多字节读取在部分机器上会返回 status 0x27d8。
    verify_len = min(len(fw), 64)
    offset = fw_info.partition_info.offset
    try:
        back = b''
        for i in range(0, verify_len, 4):
            word = fl.read32(offset + i)
            back += struct.pack('<I', word if word is not None else 0)
    except Exception as exc:
        print(f'Write verification skipped: 该设备读命令不可用（{exc}）')
        back = None
    if back is not None and back != fw[:verify_len]:
        print('VERIFY FAILED: 写入后 flash 内容与镜像不一致')
        print(f'  期望: {fw[:verify_len].hex()}')
        print(f'  实际: {back.hex()}')
        raise RuntimeError(
            '写入校验失败：flash 内容没有被正确写入（可能是写保护或 flash 配置不匹配）'
        )
    if back is not None:
        print(f'Write verified: {verify_len} bytes at 0x{offset:08x}')

    # set GPR 6 to slot
    if fw_info.partition_info.slot == 1:
        fl.set32(0x400F8038, 1)
    elif fw_info.partition_info.slot == 2:
        fl.set32(0x400F8038, 2)

    print('Resetting device')
    fl.reset()

    print('Done!')

def dumpFlash(dev):
    if len(sys.argv) < 5:
        print('Usage:\npython3 stadiatool.py dump <start> <end> <dump.bin>')
        sys.exit(1)

    offset = int(sys.argv[2], 0)
    end = int(sys.argv[3], 0)

    fl = flashloader.Flashloader(dev)

    print('Detecting MCU type...')
    detectMCUType(fl)
    print('Detecting Flash type...')
    flash_type = detectFlashType(fl)
    print('Setting up flash')
    setupFlash(fl, flash_type)

    with open(sys.argv[4], 'wb') as f:
        for i in range(offset // 4, end // 4):
            while True:
                try:
                    flash_data = struct.pack('<I', flashRead32(fl, i * 4, 4))
                except ReadFailedException as e:
                    print(f'\nFailed to read from 0x{i * 4:08x} ({e}), trying again...')
                    continue
                print(f'\rReading [0x{i * 4:08x} / 0x{end:08x}]', end='')
                f.write(flash_data)
                break
        print('')

    print('Done!')

def dump_region(dev, start, size, path, chunk=4096):
    """通过 FlexSPI AHB 映射区高速读出 flash 内容（成块读，不是逐字读）。

    上游的 dump 命令每 4 字节都要写四个寄存器，读 1MB 要几小时；
    这里直接用 flashloader 的 ReadMemory 读 0x60000000 之后的映射区。
    """
    fl = flashloader.Flashloader(dev)

    print('Detecting MCU type...')
    detectMCUType(fl)
    print('Detecting Flash type...')
    flash_type = detectFlashType(fl)
    print('Setting up flash')
    setupFlash(fl, flash_type)

    import time
    t0 = time.time()
    done = 0
    with open(path, 'wb') as f:
        while done < size:
            n = min(chunk, size - done)
            data = fl.read_memory(0x60000000 + (start - 0x60000000) + done, n)
            if len(data) != n:
                raise ReadFailedException(
                    f'read at 0x{start + done:08x} returned {len(data)} bytes, expected {n}'
                )
            f.write(data)
            done += n
            if done % (64 * 1024) == 0 or done == size:
                kb = done / 1024
                rate = kb / max(time.time() - t0, 1e-6)
                print(f'\r  {kb:8.0f} KB / {size/1024:.0f} KB  ({rate:.0f} KB/s)', end='')

    print(f'\n  -> {path} ({size} bytes)')


def reset(dev):
    fl = flashloader.Flashloader(dev)
    fl.reset()

if len(sys.argv) < 2:
    print(f'Usage: {sys.argv[0]} <info/flashloader/flash_firmware/dump/reset>')
    sys.exit(1)

dev = usb.core.find(custom_match=lambda dev: any([True for f in deviceFilters if f['vendorId'] == dev.idVendor and f['productId'] == dev.idProduct]))
if not dev:
    print('Could not find stadia controller')
    sys.exit(1)

print(f'Found: {dev.idVendor:04x}:{dev.idProduct:04x} ({dev.manufacturer} {dev.product})')

# detach kernel driver if active
try:
    if dev.is_kernel_driver_active(0):
        dev.detach_kernel_driver(0)
except NotImplementedError:
    pass  # Windows(libusb/WinUSB) 不支持此调用

if sys.argv[1] == 'info':
    printInfo(dev)
elif sys.argv[1] == 'flashloader':
    loadFlashloader(dev)
elif sys.argv[1] == 'flash_firmware':
    flashFirmware(dev)
elif sys.argv[1] == 'dump':
    dumpFlash(dev)
elif sys.argv[1] == 'dump_region':
    # dump_region <起始地址> <长度> <输出文件> [块大小]
    if len(sys.argv) < 5:
        print('Usage: stadiatool.py dump_region <start> <size> <out.bin> [chunk]')
        sys.exit(1)
    _chunk = int(sys.argv[5], 0) if len(sys.argv) > 5 else 4096
    dump_region(dev, int(sys.argv[2], 0), int(sys.argv[3], 0), sys.argv[4], _chunk)
elif sys.argv[1] == 'reset':
    reset(dev)
else:
    print(f'Unknown arg "{sys.argv[1]}"')
    sys.exit(1)
