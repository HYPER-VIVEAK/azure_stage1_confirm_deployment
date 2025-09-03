import azure.functions as func
import logging
import os
import json
import base64
from azure.storage.blob import BlobServiceClient
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric import padding

app = func.FunctionApp()

# ================= CONFIG =================
BLOB_CONNECTION_STRING = os.environ["AzureWebJobsStorage"]
BLOB_CONTAINER_NAME = "iotmessages"

# Load private key (Base64-encoded PEM from App Settings)
private_key_b64 = os.environ["PRIVATE_KEY"]
private_key_pem_bytes = base64.b64decode(private_key_b64)
private_key = serialization.load_pem_private_key(private_key_pem_bytes, password=None)

# Blob client (auto-create container if not exists)
blob_service_client = BlobServiceClient.from_connection_string(BLOB_CONNECTION_STRING)
try:
    blob_service_client.create_container(BLOB_CONTAINER_NAME)
except Exception:
    pass


# ================= SIT DECRYPTION =================
def ROR8(x, n):
    return ((x >> n) | ((x & 0xFF) << (8 - n))) & 0xFF

def sit_decrypt_round(block, key_byte):
    for i in range(8):
        temp = block[i] ^ key_byte
        block[i] = ROR8(temp, 1)
    return block

def SIT_decrypt(block8, key_bytes):
    for r in range(15, -1, -1):
        sit_decrypt_round(block8, key_bytes[r % 8])
    return block8


# ================= FUNCTION =================
@app.event_hub_message_trigger(
    arg_name="azeventhub",
    event_hub_name="iot",
    connection="namespaceiot_RootManageSharedAccessKey_EVENTHUB"  # matches App Setting name
)
def eventhub_trigger(azeventhub: func.EventHubEvent):
    try:
        # ---- Parse EventHub message ----
        body = azeventhub.get_body().decode("utf-8")
        logging.info(f"EventHub raw message: {body}")
        payload = json.loads(body)

        encrypted_session_key_b64 = payload["encrypted_session_key"]
        encrypted_data_b64 = payload["encrypted_data"]

        # ---- RSA Decrypt session key ----
        session_key = private_key.decrypt(
            base64.b64decode(encrypted_session_key_b64),
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA1()),   # must match PyCryptodome default
                algorithm=hashes.SHA1(),
                label=None
            )
        )

        # ---- SIT Decrypt data ----
        ciphertext = base64.b64decode(encrypted_data_b64)
        decrypted_bytes = bytearray()
        for i in range(0, len(ciphertext), 8):
            block = bytearray(ciphertext[i:i+8])
            SIT_decrypt(block, session_key)
            decrypted_bytes.extend(block)

        # Strip Arduino’s null padding
        final_plaintext = decrypted_bytes.rstrip(b"\x00")

        # Decode safely to UTF-8 text
        decoded_text = final_plaintext.decode("utf-8", errors="ignore")
        logging.info(f"Decrypted message: {decoded_text}")

        # ---- Store only decrypted JSON in Blob ----
        blob_name = f"decrypted_{azeventhub.enqueued_time.isoformat()}.json"
        blob_client = blob_service_client.get_blob_client(
            container=BLOB_CONTAINER_NAME, blob=blob_name
        )
        blob_client.upload_blob(decoded_text, overwrite=True)

        logging.info(f"Stored decrypted JSON to blob: {blob_name}")

    except Exception as e:
        logging.error(f"Error in eventhub_trigger: {e}")
