"""Minimal SX127x (Ra-02 / SX1278) LoRa driver for MicroPython on RP2040.

Transmit and receive use polling of the IRQ flags, so DIO0 does not need to be
wired. Tested against the register map of the Semtech SX1276/77/78/79 family.

SPI mode 0, 3.3 V logic only. Always fit an antenna before transmitting.
"""
import time

_REG_FIFO = 0x00
_REG_OP_MODE = 0x01
_REG_FR_MSB = 0x06
_REG_FR_MID = 0x07
_REG_FR_LSB = 0x08
_REG_PA_CONFIG = 0x09
_REG_PA_RAMP = 0x0A
_REG_OCP = 0x0B
_REG_LNA = 0x0C
_REG_FIFO_ADDR_PTR = 0x0D
_REG_FIFO_TX_BASE_ADDR = 0x0E
_REG_FIFO_RX_BASE_ADDR = 0x0F
_REG_FIFO_RX_CURRENT_ADDR = 0x10
_REG_IRQ_FLAGS = 0x12
_REG_RX_NB_BYTES = 0x13
_REG_PKT_SNR_VALUE = 0x19
_REG_PKT_RSSI_VALUE = 0x1A
_REG_MODEM_CONFIG_1 = 0x1D
_REG_MODEM_CONFIG_2 = 0x1E
_REG_SYMB_TIMEOUT_LSB = 0x1F
_REG_PREAMBLE_MSB = 0x20
_REG_PREAMBLE_LSB = 0x21
_REG_PAYLOAD_LENGTH = 0x22
_REG_MODEM_CONFIG_3 = 0x26
_REG_DETECT_OPTIMIZE = 0x31
_REG_SYNC_WORD = 0x39
_REG_DIO_MAPPING_1 = 0x40
_REG_VERSION = 0x42

_MODE_SLEEP = 0x80
_MODE_STANDBY = 0x81
_MODE_TX = 0x83
_MODE_RX_CONT = 0x85

_IRQ_TX_DONE = 0x08
_IRQ_RX_DONE = 0x40
_IRQ_CRC_ERROR = 0x20

_BW_CODES = {
    7: 0, 10: 1, 15: 2, 20: 3, 31: 4, 41: 5, 62: 6, 125: 7, 250: 8, 500: 9,
}


class SX127x:
    def __init__(
        self,
        spi,
        cs,
        reset,
        frequency=433000000,
        spreading_factor=9,
        bandwidth_khz=125,
        coding_rate=5,
        sync_word=0x12,
        tx_power=17,
        preamble=8,
    ):
        self.spi = spi
        self.cs = cs
        self.reset = reset
        self.frequency = frequency
        self.spreading_factor = spreading_factor
        self.bandwidth_khz = bandwidth_khz
        self.coding_rate = coding_rate
        self.sync_word = sync_word
        self.tx_power = tx_power
        self.preamble = preamble
        self.last_rssi = None
        self.last_snr = None
        self.version = None
        self._rx_cont = False

    # ------------------------------------------------------------------- SPI
    def _read(self, address):
        self.cs.value(0)
        self.spi.write(bytes([address & 0x7F]))
        value = self.spi.read(1)[0]
        self.cs.value(1)
        return value

    def _write(self, address, value):
        self.cs.value(0)
        self.spi.write(bytes([address | 0x80, value & 0xFF]))
        self.cs.value(1)

    def _write_buf(self, address, data):
        self.cs.value(0)
        self.spi.write(bytes([address | 0x80]) + bytes(data))
        self.cs.value(1)

    def _read_buf(self, address, length):
        self.cs.value(0)
        self.spi.write(bytes([address & 0x7F]))
        data = self.spi.read(length)
        self.cs.value(1)
        return data

    # ------------------------------------------------------------------ setup
    def begin(self):
        self.cs.value(1)
        self.reset.value(0)
        time.sleep_ms(10)
        self.reset.value(1)
        time.sleep_ms(20)

        self.version = self._read(_REG_VERSION)
        if self.version != 0x12:
            raise OSError("SX127x not found (version=0x%02X)" % self.version)

        self._write(_REG_OP_MODE, _MODE_SLEEP)
        time.sleep_ms(10)
        self._write(_REG_OP_MODE, _MODE_STANDBY)
        self._configure()
        return True

    def _configure(self):
        self._set_frequency()
        # PA_BOOST, +17 dBm; OCP ~240 mA
        self._write(_REG_PA_CONFIG, 0x8F)
        self._write(_REG_OCP, 0x2B)
        self._write(_REG_LNA, 0x23)  # LNA gain + boost
        self._write(_REG_PA_RAMP, 0x09)

        bandwidth_code = _BW_CODES.get(self.bandwidth_khz)
        if bandwidth_code is None:
            raise ValueError("unsupported bandwidth")
        if not 5 <= self.coding_rate <= 8:
            raise ValueError("coding_rate must be 5..8")
        config1 = (bandwidth_code << 4) | ((self.coding_rate - 4) << 1)
        self._write(_REG_MODEM_CONFIG_1, config1)

        if not 6 <= self.spreading_factor <= 12:
            raise ValueError("spreading_factor must be 6..12")
        config2 = (self.spreading_factor << 4) | 0x04  # payload CRC on
        self._write(_REG_MODEM_CONFIG_2, config2)
        self._write(_REG_SYMB_TIMEOUT_LSB, 0x00)

        low_data_rate = self.spreading_factor >= 11 and self.bandwidth_khz == 125
        self._write(_REG_MODEM_CONFIG_3, 0x04 | (0x08 if low_data_rate else 0))
        self._write(_REG_DETECT_OPTIMIZE, 0x03)

        self._write(_REG_PREAMBLE_MSB, (self.preamble >> 8) & 0xFF)
        self._write(_REG_PREAMBLE_LSB, self.preamble & 0xFF)
        self._write(_REG_SYNC_WORD, self.sync_word)
        self._write(_REG_FIFO_TX_BASE_ADDR, 0x00)
        self._write(_REG_FIFO_RX_BASE_ADDR, 0x00)
        self._write(_REG_DIO_MAPPING_1, 0x00)  # DIO0 = RxDone

    def _set_frequency(self):
        frf = (int(self.frequency) << 19) // 32000000
        self._write(_REG_FR_MSB, (frf >> 16) & 0xFF)
        self._write(_REG_FR_MID, (frf >> 8) & 0xFF)
        self._write(_REG_FR_LSB, frf & 0xFF)

    def _set_mode(self, mode):
        self._write(_REG_OP_MODE, mode)
        time.sleep_ms(2)

    def standby(self):
        self._set_mode(_MODE_STANDBY)

    def sleep(self):
        self._set_mode(_MODE_SLEEP)

    # -------------------------------------------------------------------- TX
    def send(self, payload, timeout_ms=4000):
        payload = bytes(payload)
        if len(payload) > 255:
            raise ValueError("payload exceeds 255 bytes")

        self._rx_cont = False
        self._set_mode(_MODE_STANDBY)
        self._write(_REG_FIFO_ADDR_PTR, 0x00)
        self._write(_REG_FIFO_TX_BASE_ADDR, 0x00)
        self._write_buf(_REG_FIFO, payload)
        self._write(_REG_PAYLOAD_LENGTH, len(payload))
        self._write(_REG_IRQ_FLAGS, 0xFF)
        self._set_mode(_MODE_TX)

        start = time.ticks_ms()
        while not (self._read(_REG_IRQ_FLAGS) & _IRQ_TX_DONE):
            if time.ticks_diff(time.ticks_ms(), start) > timeout_ms:
                self._set_mode(_MODE_STANDBY)
                return False
            time.sleep_ms(2)

        self._write(_REG_IRQ_FLAGS, _IRQ_TX_DONE)
        self._set_mode(_MODE_STANDBY)
        return True

    # -------------------------------------------------------------------- RX
    def receive(self, timeout_ms=1000):
        if not self._rx_cont:
            self._set_mode(_MODE_RX_CONT)
            self._write(_REG_IRQ_FLAGS, 0xFF)
            self._rx_cont = True
        start = time.ticks_ms()
        while True:
            flags = self._read(_REG_IRQ_FLAGS)
            if flags & _IRQ_RX_DONE:
                break
            if time.ticks_diff(time.ticks_ms(), start) > timeout_ms:
                # Stay in continuous RX. Dropping to standby here can abort a
                # packet that is midway through reception and lose it.
                return None
            time.sleep_ms(2)

        self._rx_cont = False
        self._write(_REG_IRQ_FLAGS, _IRQ_RX_DONE)
        self.last_rssi = self._read(_REG_PKT_RSSI_VALUE) - 157
        snr = self._read(_REG_PKT_SNR_VALUE)
        if snr > 127:
            snr -= 256
        self.last_snr = snr / 4.0

        if flags & _IRQ_CRC_ERROR:
            self._write(_REG_IRQ_FLAGS, _IRQ_CRC_ERROR)
            self._set_mode(_MODE_STANDBY)
            return None

        length = self._read(_REG_RX_NB_BYTES)
        offset = self._read(_REG_FIFO_RX_CURRENT_ADDR)
        self._write(_REG_FIFO_ADDR_PTR, offset)
        payload = self._read_buf(_REG_FIFO, length)
        self._set_mode(_MODE_STANDBY)
        return payload
