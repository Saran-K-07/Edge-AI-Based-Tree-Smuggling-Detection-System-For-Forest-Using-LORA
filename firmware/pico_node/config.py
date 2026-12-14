"""Pico node settings. Edit NODE_ID per node and keep LoRa settings identical
to the gateway config.yaml (frequency, SF, bandwidth, coding rate, sync word).
"""

NODE_ID = "N1"

# LoRa / Ra-02
LORA_FREQUENCY = 433_000_000   # Hz
LORA_SPREADING_FACTOR = 9
LORA_BANDWIDTH_KHZ = 125
LORA_CODING_RATE = 5           # 4/5
LORA_SYNC_WORD = 0x12
LORA_TX_POWER = 17             # dBm
LORA_PREAMBLE = 8
LORA_REPEATS = 2               # send each packet N times
REPEAT_DELAY_MS = 300

# SPI pins (Ra-02 -> Pico)
SCK_PIN = 2
MOSI_PIN = 3
MISO_PIN = 4
CS_PIN = 5
RESET_PIN = 6

# Vibration sensor (SW-18010P)
SENSOR_PIN = 15
SENSOR_ACTIVE_LOW = True       # raw switch to GND = True; comparator module = False
SENSOR_PULL = "up"             # "up" for a bare switch, "down" for an active-high module
DEBOUNCE_MS = 2
VIB_THRESHOLD = 8              # pulses per 1 s window to count as an event
VIB_WINDOWS = 2                # consecutive windows above threshold
VIB_COOLDOWN_S = 60

HEARTBEAT_INTERVAL_S = 900
LED_PIN = 25

# Battery sensing: 12 V pack through a divider on ADC0 (GP26).
# For Pico VSYS instead, set BATTERY_ADC_PIN = 3 and BATTERY_DIVIDER = 3.
BATTERY_ADC_PIN = 26
BATTERY_DIVIDER = 4.70         # (R1 + R2) / R2, e.g. 10k + 2.7k
LOW_BATTERY_V = 11.8
