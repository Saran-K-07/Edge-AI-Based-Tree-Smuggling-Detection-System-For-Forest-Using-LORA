"""Pico base station settings.

Keep the LoRa settings identical to config.example.yaml on the Pi node.
Set PHONE_NUMBERS before deployment.
"""

BASE_ID = "B1"

# Optional local override: create config_local.py with
#   PHONE_NUMBERS = ["+91XXXXXXXXXX"]
# on the Pico (and locally) so real phone numbers stay out of git.
try:
    from config_local import PHONE_NUMBERS
except ImportError:
    PHONE_NUMBERS = ["+91XXXXXXXXXX"]   # placeholder; add ranger numbers

# LoRa / Ra-02
LORA_FREQUENCY = 433_000_000
LORA_SPREADING_FACTOR = 9
LORA_BANDWIDTH_KHZ = 125
LORA_CODING_RATE = 5
LORA_SYNC_WORD = 0x12
LORA_TX_POWER = 17
LORA_PREAMBLE = 8

# SPI pins (Ra-02 -> Pico)
SCK_PIN = 2
MOSI_PIN = 3
MISO_PIN = 4
CS_PIN = 5
RESET_PIN = 6

# SIM800L on UART0 (GP0 TX -> SIM RX through a divider, GP1 RX <- SIM TX)
SIM800_UART_ID = 0
SIM800_TX_PIN = 0
SIM800_RX_PIN = 1
SIM800_BAUD = 9600
SIM800_RETRIES = 2
NETWORK_TIMEOUT_S = 60

# Serial monitor / status
STATUS_INTERVAL_S = 10

DEDUPE_WINDOW_S = 600
LED_PIN = 25
BUZZER_PIN = 15
