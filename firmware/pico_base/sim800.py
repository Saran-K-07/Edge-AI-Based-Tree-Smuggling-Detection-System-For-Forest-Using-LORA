"""Minimal SIM800L AT-command driver for MicroPython on RP2040.

The module needs a dedicated 4.0 V supply capable of 2 A peaks, a 1000 uF
capacitor, and a level divider on its RX line. UART0 at 9600 baud.
"""
import time


class SIM800:
    def __init__(self, uart, logger=print):
        self.uart = uart
        self.log = logger
        self.registered = False

    # ---------------------------------------------------------------- helpers
    def _read_until(self, tokens, timeout_ms):
        buffer = b""
        start = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), start) < timeout_ms:
            if self.uart.any():
                chunk = self.uart.read()
                if chunk:
                    buffer += chunk
                    for token in tokens:
                        if token in buffer:
                            return buffer
            time.sleep_ms(20)
        return buffer

    def command(self, cmd, timeout_ms=3000):
        self.uart.write((cmd + "\r\n").encode())
        response = self._read_until((b"OK", b"ERROR"), timeout_ms)
        return b"OK" in response

    def query(self, cmd, timeout_ms=3000):
        self.uart.write((cmd + "\r\n").encode())
        return self._read_until((b"OK", b"ERROR"), timeout_ms)

    # ------------------------------------------------------------------ setup
    def init(self):
        time.sleep_ms(1200)          # module boot / network attach
        self.uart.write(b"\r\n")
        time.sleep_ms(300)
        try:
            self.uart.read()
        except Exception:
            pass

        ready = False
        for _ in range(5):
            if self.command("AT", 1000):
                ready = True
                break
            time.sleep_ms(500)
        if not ready:
            return False
        self.command("ATE0")         # echo off
        self.command("AT+CMGF=1")    # SMS text mode
        return True

    def wait_for_network(self, timeout_s=60):
        start = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), start) < timeout_s * 1000:
            response = self.query("AT+CREG?", 2000)
            if b",1" in response or b",5" in response:
                self.registered = True
                return True
            time.sleep(1)
        return False

    def signal_quality(self):
        response = self.query("AT+CSQ", 2000)
        marker = response.find(b"+CSQ:")
        if marker < 0:
            return None
        try:
            return int(response[marker + 5:].split(b",")[0])
        except (ValueError, IndexError):
            return None

    # ------------------------------------------------------------------- SMS
    def send_sms(self, number, text):
        self.uart.write(('\r\nAT+CMGS="%s"\r' % number).encode())
        response = self._read_until((b">", b"ERROR"), 5000)
        if b">" not in response:
            return False
        self.uart.write(text.encode("ascii", "replace") + b"\x1a")
        response = self._read_until((b"+CMGS", b"ERROR"), 30000)
        return b"+CMGS" in response

    def time_string(self):
        """Return 'dd/mm HH:MM' from the network clock, or None."""
        response = self.query("AT+CCLK?", 3000)
        start = response.find(b'"')
        end = response.find(b'"', start + 1)
        if start < 0 or end <= start:
            return None
        try:
            raw = response[start + 1:end].decode()
            date_part, time_part = raw.split(",")
            year, month, day = date_part.split("/")
            return "%s/%s %s" % (day, month, time_part[:5])
        except (ValueError, IndexError):
            return None
