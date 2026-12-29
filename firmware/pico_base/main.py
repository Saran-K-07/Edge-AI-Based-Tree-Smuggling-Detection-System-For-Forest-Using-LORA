"""Pico base station: LoRa receiver + SIM800L SMS alerting.

Wiring (Ra-02 / SX1278):
    3.3V -> 3V3 (pin 36)      SCK  -> GP2 (pin 4)
    GND  -> GND (pin 38)      MOSI -> GP3 (pin 5)
                              MISO -> GP4 (pin 6)
                              NSS  -> GP5 (pin 7)
                              RESET-> GP6 (pin 9)

SIM800L:
    VCC -> dedicated buck set to 4.0 V / 2 A, 1000 uF capacitor at the module
    GND -> common ground
    TXD -> Pico GP1 (UART0 RX)
    RXD -> Pico GP0 (UART0 TX) through a 1k/2k divider

Buzzer -> GP15, status LED -> GP25.
"""
import json
import machine
import time

from config import (
    BASE_ID, PHONE_NUMBERS,
    LORA_FREQUENCY, LORA_SPREADING_FACTOR, LORA_BANDWIDTH_KHZ,
    LORA_CODING_RATE, LORA_SYNC_WORD, LORA_TX_POWER, LORA_PREAMBLE,
    SCK_PIN, MOSI_PIN, MISO_PIN, CS_PIN, RESET_PIN,
    SIM800_UART_ID, SIM800_TX_PIN, SIM800_RX_PIN, SIM800_BAUD,
    SIM800_RETRIES, NETWORK_TIMEOUT_S, DEDUPE_WINDOW_S,
    LED_PIN, BUZZER_PIN,
)
from sx127x import SX127x
from sim800 import SIM800

MAGIC = "TS1"
# adafruit_rfm9x on the Pi uses RadioHead framing: 4 header bytes before JSON.
RADIOHEAD_HEADER = bytes((0xFF, 0x01, 0x00, 0x00))
led = machine.Pin(LED_PIN, machine.Pin.OUT)
buzzer = machine.Pin(BUZZER_PIN, machine.Pin.OUT)
seen = {}
sms_ready = False


def beep(times=2, delay_ms=90):
    for _ in range(times):
        buzzer.value(1)
        time.sleep_ms(delay_ms)
        buzzer.value(0)
        time.sleep_ms(delay_ms)


def init_lora():
    spi = machine.SPI(
        0,
        baudrate=1_000_000,
        polarity=0,
        phase=0,
        sck=machine.Pin(SCK_PIN),
        mosi=machine.Pin(MOSI_PIN),
        miso=machine.Pin(MISO_PIN),
    )
    radio = SX127x(
        spi,
        machine.Pin(CS_PIN, machine.Pin.OUT, value=1),
        machine.Pin(RESET_PIN, machine.Pin.OUT, value=1),
        frequency=LORA_FREQUENCY,
        spreading_factor=LORA_SPREADING_FACTOR,
        bandwidth_khz=LORA_BANDWIDTH_KHZ,
        coding_rate=LORA_CODING_RATE,
        sync_word=LORA_SYNC_WORD,
        tx_power=LORA_TX_POWER,
        preamble=LORA_PREAMBLE,
    )
    while True:
        try:
            radio.begin()
            print("LoRa ready (version 0x%02X)" % radio.version)
            return radio
        except Exception as exc:
            print("LoRa init failed:", exc)
            beep(3, 100)
            time.sleep(2)


def init_sim():
    uart = machine.UART(
        SIM800_UART_ID,
        baudrate=SIM800_BAUD,
        tx=machine.Pin(SIM800_TX_PIN),
        rx=machine.Pin(SIM800_RX_PIN),
        timeout=0,
    )
    modem = SIM800(uart, print)
    if not modem.init():
        print("SIM800L not responding - check 4 V supply and UART")
        return modem, False
    if modem.wait_for_network(NETWORK_TIMEOUT_S):
        print("SIM registered, signal", modem.signal_quality())
    else:
        print("SIM not registered yet; SMS will be retried per alert")
    return modem, True


def send_ack(node_id, seq, ok):
    packet = {
        "m": MAGIC,
        "t": "ACK",
        "i": BASE_ID,
        "s": 0,
        "a": int(seq),
        "o": 1 if ok else 0,
    }
    payload = json.dumps(packet, separators=(",", ":")).encode()
    radio.send(RADIOHEAD_HEADER + payload)


def unwrap_payload(raw):
    """Accept frames from the Pi (RadioHead header) or raw JSON frames."""
    if raw and raw[:1] == b"{":
        return raw
    if raw and len(raw) > 4:
        return raw[4:]
    return raw


def sensor_text(flags):
    names = []
    if "V" in flags:
        names.append("vibration")
    if "S" in flags:
        names.append("sound")
    return "+".join(names) if names else "vision"


def format_alert(packet, modem):
    label = str(packet.get("l", "activity"))[:20]
    score = packet.get("f")
    confidence = ""
    if isinstance(score, (int, float)):
        confidence = " %d%%" % round(score * 100)
    when = modem.time_string() or "now"
    flags = str(packet.get("g", ""))
    return "TREE ALERT %s: %s%s (%s) %s" % (
        BASE_ID, label, confidence, sensor_text(flags), when,
    )


def send_alert_sms(packet, modem):
    global sms_ready
    if not sms_ready:
        sms_ready = modem.init() and modem.wait_for_network(20)
    if not sms_ready:
        return False

    message = format_alert(packet, modem)
    print("SMS:", message)
    for number in PHONE_NUMBERS:
        for attempt in range(SIM800_RETRIES):
            if modem.send_sms(number, message):
                print("SMS sent to", number)
                return True
            print("SMS attempt", attempt + 1, "failed for", number)
            time.sleep(2)
    return False


def prune_seen(now):
    cutoff = DEDUPE_WINDOW_S * 1000
    for key in list(seen):
        if time.ticks_diff(now, seen[key][0]) > cutoff:
            del seen[key]


radio = init_lora()
modem, sms_ready = init_sim()

print("Forest Guard base", BASE_ID, "monitoring LoRa")
beep(1, 120)
led.value(1)
time.sleep_ms(200)
led.value(0)

last_blink = time.ticks_ms()

while True:
    raw = radio.receive(timeout_ms=500)
    now = time.ticks_ms()

    if time.ticks_diff(now, last_blink) > 5000:
        led.value(1 if not led.value() else 0)
        last_blink = now

    if raw is None:
        continue

    raw = unwrap_payload(raw)
    try:
        packet = json.loads(raw)
    except ValueError:
        print("bad packet:", raw)
        continue
    if not isinstance(packet, dict) or packet.get("m") != MAGIC:
        continue

    kind = packet.get("t")
    node_id = str(packet.get("i", "?"))
    seq = int(packet.get("s", 0))

    if kind == "ACK":
        continue

    prune_seen(now)
    key = node_id + ":" + str(seq)
    if key in seen:
        print("duplicate", key, "- re-ACK")
        send_ack(node_id, seq, seen[key][1])
        continue

    ok = True
    if kind == "ALERT":
        print("ALERT from", node_id, packet)
        ok = send_alert_sms(packet, modem)
        if ok:
            beep(3, 100)
        else:
            beep(6, 60)
    elif kind == "TEST":
        print("TEST from", node_id)
        ok = send_alert_sms(
            {"l": "test", "f": 1.0, "g": ""}, modem
        )
        if ok:
            beep(1, 100)
    elif kind == "HB":
        print("HB from", node_id, "uptime", packet.get("u"))
    elif kind == "VIB":
        print("legacy VIB from", node_id)
        ok = send_alert_sms(
            {"l": "vibration", "f": None, "g": "V"}, modem
        )
    else:
        print("unknown packet", packet)
        continue

    seen[key] = (now, ok)
    send_ack(node_id, seq, ok)
