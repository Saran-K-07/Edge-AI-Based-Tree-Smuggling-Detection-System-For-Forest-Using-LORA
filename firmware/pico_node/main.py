"""Pico vibration-alert node for the tree-smuggling detection system.

Wiring (Ra-02 / SX1278):
    3.3V -> 3V3 (pin 36)      SCK  -> GP2 (pin 4)
    GND  -> GND (pin 38)      MOSI -> GP3 (pin 5)
                              MISO -> GP4 (pin 6)
                              NSS  -> GP5 (pin 7)
                              RESET-> GP6 (pin 9)

SW-18010P: one leg to GND, other to GP15 (pin 20). The internal pull-up keeps
the pin high and each vibration pulse pulls it low.

Power: 12 V pack -> buck (5 V) -> VSYS (pin 39); battery divider -> GP26.
"""
import json
import machine
import time
import random

from config import (
    NODE_ID, LORA_FREQUENCY, LORA_SPREADING_FACTOR, LORA_BANDWIDTH_KHZ,
    LORA_CODING_RATE, LORA_SYNC_WORD, LORA_TX_POWER, LORA_PREAMBLE,
    LORA_REPEATS, REPEAT_DELAY_MS,
    SCK_PIN, MOSI_PIN, MISO_PIN, CS_PIN, RESET_PIN,
    SENSOR_PIN, SENSOR_ACTIVE_LOW, SENSOR_PULL, DEBOUNCE_MS,
    VIB_THRESHOLD, VIB_WINDOWS, VIB_COOLDOWN_S,
    HEARTBEAT_INTERVAL_S, LED_PIN,
    BATTERY_ADC_PIN, BATTERY_DIVIDER,
)
from sx127x import SX127x

MAGIC = "TS1"

machine.freq(48_000_000)

led = machine.Pin(LED_PIN, machine.Pin.OUT)
sensor = machine.Pin(
    SENSOR_PIN,
    machine.Pin.IN,
    machine.Pin.PULL_UP if SENSOR_PULL == "up" else machine.Pin.PULL_DOWN,
)
adc = machine.ADC(BATTERY_ADC_PIN)

spi = machine.SPI(
    0,
    baudrate=1_000_000,
    polarity=0,
    phase=0,
    sck=machine.Pin(SCK_PIN),
    mosi=machine.Pin(MOSI_PIN),
    miso=machine.Pin(MISO_PIN),
)
lora = SX127x(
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

pulses = [0]
last_edge = [0]
sequence = [0]
started = time.time()


def _on_edge(_pin):
    now = time.ticks_ms()
    if time.ticks_diff(now, last_edge[0]) >= DEBOUNCE_MS:
        last_edge[0] = now
        pulses[0] += 1


def blink(times=3, delay_ms=80):
    for _ in range(times):
        led.value(1)
        time.sleep_ms(delay_ms)
        led.value(0)
        time.sleep_ms(delay_ms)


def battery_voltage():
    raw = adc.read_u16()
    volts = raw / 65535 * 3.3
    if BATTERY_ADC_PIN == 3:
        return volts * 3
    return volts * BATTERY_DIVIDER


def send(kind, count=0):
    sequence[0] = (sequence[0] + 1) % 2_000_000_000
    packet = {
        "m": MAGIC,
        "t": kind,
        "i": NODE_ID,
        "s": sequence[0],
        "u": int(time.time() - started),
    }
    if count:
        packet["c"] = int(count)
    voltage = battery_voltage()
    if voltage > 0.5:
        packet["v"] = round(voltage, 2)

    payload = json.dumps(packet, separators=(",", ":")).encode()
    ok = False
    for _ in range(LORA_REPEATS):
        ok = lora.send(payload)
        print("TX", kind, len(payload), "bytes", "ok" if ok else "timeout")
        time.sleep_ms(REPEAT_DELAY_MS + random.randint(0, 150))
    return ok


def init_lora():
    while True:
        try:
            lora.begin()
            print("LoRa ready (SX127x version 0x%02X)" % lora.version)
            return
        except Exception as exc:
            print("LoRa init failed:", exc)
            blink(4, 100)
            time.sleep(2)


trigger = machine.Pin.IRQ_FALLING if SENSOR_ACTIVE_LOW else machine.Pin.IRQ_RISING
sensor.irq(trigger=trigger, handler=_on_edge)

print("Forest Guard node", NODE_ID, "booting")
blink(2, 100)
init_lora()
watchdog = machine.WDT(timeout=8000)
print("Monitoring vibration sensor on GP%d" % SENSOR_PIN)

windows_above = 0
cooldown_until = time.ticks_add(time.ticks_ms(), 5000)
last_heartbeat = time.ticks_ms()

while True:
    watchdog.feed()
    time.sleep(1)
    watchdog.feed()

    count = pulses[0]
    pulses[0] = 0
    led.value(1 if count else 0)

    if count >= VIB_THRESHOLD:
        windows_above += 1
    else:
        windows_above = 0

    now = time.ticks_ms()
    if (
        windows_above >= VIB_WINDOWS
        and time.ticks_diff(now, cooldown_until) > 0
    ):
        print("Vibration detected:", count, "pulses")
        try:
            send("VIB", count)
        except Exception as exc:
            print("TX error:", exc)
        cooldown_until = time.ticks_add(now, VIB_COOLDOWN_S * 1000)
        windows_above = 0
        blink(2, 60)

    if time.ticks_diff(now, last_heartbeat) >= HEARTBEAT_INTERVAL_S * 1000:
        try:
            send("HB")
        except Exception as exc:
            print("HB error:", exc)
        last_heartbeat = now
