
import os
import re
import json
import base64
import time
import serial
from pathlib import Path

try:
    from serial.tools import list_ports
    from Crypto.PublicKey import RSA
    from Crypto.Cipher import PKCS1_OAEP
    from azure.iot.device import IoTHubDeviceClient, Message
except ImportError:
    print("Installing missing dependencies...")
    os.system('pip install azure-iot-device pycryptodome pyserial')
    from serial.tools import list_ports
    from Crypto.PublicKey import RSA
    from Crypto.Cipher import PKCS1_OAEP
    from azure.iot.device import IoTHubDeviceClient, Message

# ================== SETTINGS ==================
SERIAL_PORT = "COM5"          # change to your Arduino port
BAUD_RATE   = 9600
SERIAL_TIMEOUT_S = 2
CONNECTION_STRING = "HostName=iothub-v.azure-devices.net;DeviceId=arduino;SharedAccessKey=nq2SHoKwtXu2LziPkdL64j+JZBfHSIEFXDtAbx1Ksbg="
# ===================================================

KEY_DIR = Path("./keys")
PUB_PEM = KEY_DIR / "public.pem"
PRIV_PEM = KEY_DIR / "private.pem"

LINE_RE = re.compile(r"^\s*([A-Za-z0-9+/=]+)\|([A-Za-z0-9+/=]+)\s*$")

# ============= RSA HELPERS =============
def ensure_rsa_keys():
    KEY_DIR.mkdir(parents=True, exist_ok=True)
    if PRIV_PEM.exists() and PUB_PEM.exists():
        print("[RSA] Found existing keypair.")
        priv_key_obj = RSA.import_key(PRIV_PEM.read_bytes())
        pub_key_obj = RSA.import_key(PUB_PEM.read_bytes())
    else:
        print("[RSA] Generating new RSA keypair (2048 bits)...")
        priv_key_obj = RSA.generate(2048)
        pub_key_obj = priv_key_obj.publickey()
        PRIV_PEM.write_bytes(priv_key_obj.export_key())
        PUB_PEM.write_bytes(pub_key_obj.export_key())
        print(f"[RSA] Keys saved under {KEY_DIR}/")
    return pub_key_obj

def rsa_encrypt_session_key(session_key_bytes, pub_key):
    cipher = PKCS1_OAEP.new(pub_key)
    ct = cipher.encrypt(session_key_bytes)
    return base64.b64encode(ct).decode("utf-8")

# ============= AZURE HELPER =============
def send_to_azure(payload: dict):
    if not CONNECTION_STRING:
        print("[Azure] Skipped (no connection string).")
        return False
    try:
        client = IoTHubDeviceClient.create_from_connection_string(CONNECTION_STRING)
        client.connect()
        client.send_message(Message(json.dumps(payload)))
        client.disconnect()
        return True
    except Exception as e:
        print(f"[Azure] Error sending: {e}")
        return False

# ============= SERIAL =============
def open_serial(port, baud, timeout_s):
    try:
        ser = serial.Serial(port, baud, timeout=timeout_s)
        print(f"[Serial] Listening on {port} @ {baud}...")
        time.sleep(2.0)
        ser.reset_input_buffer()
        return ser
    except serial.SerialException as e:
        print(f"[Serial] Could not open {port}: {e}")
        if list_ports:
            print("Available ports:")
            for p in list_ports.comports():
                print("  -", p.device)
        return None

# ============= PARSING =============
def parse_line(line: str):
    m = LINE_RE.match(line)
    if not m: return None
    key_b64, data_b64 = m.group(1), m.group(2)
    try:
        sess = base64.b64decode(key_b64, validate=True)
        if len(sess) != 8: return None
        base64.b64decode(data_b64, validate=True)  # just check validity
        return sess, data_b64
    except Exception:
        return None

# ============= MAIN LOOP =============
def main():
    pub_key = ensure_rsa_keys()
    ser = open_serial(SERIAL_PORT, BAUD_RATE, SERIAL_TIMEOUT_S)
    if not ser:
        return

    print("[Info] Waiting for Arduino data...")
    while True:
        try:
            raw_line = ser.readline()
            if not raw_line: 
                continue
            line = raw_line.decode(errors="ignore").strip()
            parsed = parse_line(line)
            if not parsed: 
                continue

            sess_key_bytes, enc_data_b64 = parsed
            enc_sess_b64 = rsa_encrypt_session_key(sess_key_bytes, pub_key)

            payload = {
                "encrypted_session_key": enc_sess_b64,
                "encrypted_data": enc_data_b64,
                "ts": int(time.time())
            }

            print("[*] Forwarding payload to Azure:")
            print(json.dumps(payload, indent=2))

            was_sent = send_to_azure(payload)
            print("[State]", "OK ✅" if was_sent else "FAILED ❌")

        except KeyboardInterrupt:
            print("\n[Info] Stopping edge client.")
            break
        except Exception as e:
            print(f"[Error] {e}")
            time.sleep(1)

if __name__ == "__main__":
    main()
