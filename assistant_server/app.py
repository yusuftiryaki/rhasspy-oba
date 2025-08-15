#!/usr/bin/env python3
import os
import subprocess
import shlex
import json
import threading
import time
from flask import Flask, request, jsonify
import paho.mqtt.client as mqtt

app = Flask(__name__)

MQTT_HOST = os.getenv("MQTT_HOST", "rhasspy")
MQTT_PORT = int(os.getenv("MQTT_PORT", "12183"))
MQTT_SITE_ID = os.getenv("MQTT_SITE_ID", "default")
MQTT_USER = os.getenv("MQTT_USER")
MQTT_PASS = os.getenv("MQTT_PASS")
DEFAULT_CONTINUE_SESSION = os.getenv("DEFAULT_CONTINUE_SESSION", "1") in ("1", "true", "True")
DEFAULT_PROMPT = os.getenv("ASSISTANT_PROMPT", "Başka bir şey ister misiniz?")
DEFAULT_FALLBACK_PROMPT = os.getenv("ASSISTANT_FALLBACK_PROMPT", "Tekrar eder misiniz?")

_connected = False
_recent_not_recognized = {}


def _on_connect(client, userdata, flags, rc):
    global _connected
    _connected = (rc == 0)
    print(f"[assistant] MQTT on_connect rc={rc}, connected={_connected}", flush=True)
    # Subscribe intent-not-recognized to keep session alive politely
    try:
        client.subscribe("hermes/nlu/intentNotRecognized", qos=1)
        client.subscribe("hermes/dialogueManager/sessionEnded", qos=1)
        print("[assistant] Subscribed to hermes/nlu/intentNotRecognized and dialogueManager/sessionEnded", flush=True)
    except Exception as e:
        print(f"[assistant] Subscribe error: {e}", flush=True)


def _on_message(client, userdata, msg):
    try:
        topic = getattr(msg, "topic", "")
        payload = msg.payload.decode("utf-8", errors="ignore") if msg.payload else "{}"
        data = json.loads(payload or "{}")

        if topic == "hermes/nlu/intentNotRecognized":
            session_id = data.get("sessionId") or data.get("session_id") or ""
            if not session_id:
                return
            lang = data.get("lang") or data.get("language")
            prompt = DEFAULT_FALLBACK_PROMPT
            _recent_not_recognized[session_id] = time.time()
            # Try to keep session alive with a polite prompt
            continue_session(session_id, prompt, lang=lang)
            print(f"[assistant] intentNotRecognized handled: session_id={session_id}", flush=True)
            return

        if topic == "hermes/dialogueManager/sessionEnded":
            session_id = data.get("sessionId") or data.get("session_id") or ""
            if not session_id:
                return
            ts = _recent_not_recognized.pop(session_id, None)
            if ts and (time.time() - ts) < 2.0:
                # Session ended immediately after notRecognized; start a new one with fallback prompt
                start_session(DEFAULT_FALLBACK_PROMPT, lang=data.get("lang") or data.get("language"))
                print(f"[assistant] sessionEnded after notRecognized -> started new session", flush=True)
            return
    except Exception as e:
        print(f"[assistant] on_message error: {e}", flush=True)


def _on_disconnect(client, userdata, rc):
    global _connected
    _connected = False
    print(f"[assistant] MQTT on_disconnect rc={rc}", flush=True)


# Basit komut çalıştırıcısı
def run(cmd, timeout: int = 5):
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
            text=True,
        )
        return proc.returncode, proc.stdout
    except Exception as e:
        return 1, str(e)


# Slot alma yardımcı fonksiyonu (Hermes/NLU şemalarının farklı varyantlarını tolere eder)
def get_slot(data: dict, name: str, default=None):
    slots = data.get("slots") or []
    # rhasspy-nlu formatı
    for s in slots:
        sname = s.get("slotName") or s.get("entity") or s.get("name")
        if sname == name:
            if isinstance(s.get("value"), dict):
                return s["value"].get("value", default)
            return s.get("value", default)
    return default


# İzinli basit komutlar (örnek)
ALLOWED_COMMANDS = {
    # Saat söyleme (EN/TR)
    "SayTime": ["sh", "-c", "date +%T"],
    "SaatKac": ["sh", "-c", "date +%T"],
}

# Servis kontrolü (varsayılan kapalı)
SERVICES_ENABLED = os.getenv("SERVICES_ENABLED", "0") in ("1", "true", "True")
ALLOWED_SERVICES = set((os.getenv("ALLOWED_SERVICES") or "").split(",")) if SERVICES_ENABLED else set()
SERVICE_NAME_MAP = {}


# MQTT istemcisi
_mqtt = mqtt.Client()
if MQTT_USER and MQTT_PASS:
    _mqtt.username_pw_set(MQTT_USER, MQTT_PASS)
_mqtt.on_connect = _on_connect
_mqtt.on_disconnect = _on_disconnect
_mqtt.on_message = _on_message
_mqtt.loop_start()
try:
    _mqtt.connect_async(MQTT_HOST, MQTT_PORT, 60)
except Exception as e:
    print(f"[assistant] Initial MQTT connect_async error: {e}", flush=True)


def _ensure_connected(timeout_sec: float = 3.0):
    """Ensure MQTT is connected before publishing (best-effort)."""
    global _connected
    if _connected:
        return True
    try:
        # Try to (re)connect synchronously
        _mqtt.reconnect_delay_set(min_delay=1, max_delay=30)
        _mqtt.connect_async(MQTT_HOST, MQTT_PORT, 60)
    except Exception as e:
        print(f"[assistant] MQTT connect_async error: {e}", flush=True)
        return False
    # Wait briefly for connection
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if _connected:
            return True
        time.sleep(0.05)
    return _connected

def continue_session(session_id: str, text: str, intent_filter=None, lang=None):
    payload = {
        "siteId": MQTT_SITE_ID,
        "sessionId": session_id,
        "text": text,
    }
    if intent_filter:
        payload["intentFilter"] = intent_filter
    if lang:
        payload["lang"] = lang
    try:
        ok = _ensure_connected()
        if not ok:
            print("[assistant] MQTT not connected, cannot publish continueSession", flush=True)
        result = _mqtt.publish("hermes/dialogueManager/continueSession", json.dumps(payload), qos=1)
        if hasattr(result, "wait_for_publish"):
            result.wait_for_publish()
        print(f"[assistant] continueSession publish rc={getattr(result, 'rc', 'n/a')} payload={payload}", flush=True)
    except Exception:
        pass

def end_session(session_id: str, text: str = ""):
    payload = {
        "siteId": MQTT_SITE_ID,
        "sessionId": session_id,
        "text": text,
    }
    try:
        ok = _ensure_connected()
        if not ok:
            print("[assistant] MQTT not connected, cannot publish endSession", flush=True)
        result = _mqtt.publish("hermes/dialogueManager/endSession", json.dumps(payload), qos=1)
        if hasattr(result, "wait_for_publish"):
            result.wait_for_publish()
        print(f"[assistant] endSession publish rc={getattr(result, 'rc', 'n/a')} payload={payload}", flush=True)
    except Exception:
        pass


def start_session(text: str, intent_filter=None, lang=None, can_be_enqueued=False, custom_data=None):
    payload = {
        "siteId": MQTT_SITE_ID,
        "init": {
            "type": "action",
            "text": text,
            "canBeEnqueued": bool(can_be_enqueued),
        },
    }
    if intent_filter:
        payload["init"]["intentFilter"] = intent_filter
    if lang:
        payload["init"]["lang"] = lang
    if custom_data is not None:
        payload["customData"] = str(custom_data)
    try:
        ok = _ensure_connected()
        if not ok:
            print("[assistant] MQTT not connected, cannot publish startSession", flush=True)
        result = _mqtt.publish("hermes/dialogueManager/startSession", json.dumps(payload), qos=1)
        if hasattr(result, "wait_for_publish"):
            result.wait_for_publish()
        print(f"[assistant] startSession publish rc={getattr(result, 'rc', 'n/a')} payload={payload}", flush=True)
    except Exception:
        pass


def _respond_default(speech_text: str, session_id: str, lang: str = None, intent_filter=None):
    """Return a JSON response, and if session_id exists keep the session open by default.
    This also publishes a continueSession with a configurable prompt.
    """
    if session_id and DEFAULT_CONTINUE_SESSION:
        # Sadece HTTP cevap şemasıyla devam ettir (MQTT'ye ayrıca continue yayınlama)
        return jsonify({
            "speech": {"text": speech_text},
            "siteId": MQTT_SITE_ID,
            "sessionId": session_id,
            "text": DEFAULT_PROMPT,
            "continueSession": True,
            "intentFilter": intent_filter,
            "session": {
                "text": DEFAULT_PROMPT,
                "continueSession": True,
                "intentFilter": intent_filter
            }
        })
    return jsonify({"speech": {"text": speech_text}})

def handle_wifi(on: bool):
    # Gerekiyorsa host DBus mount edilmelidir: /var/run/dbus:/var/run/dbus
    cmd = ["nmcli", "radio", "wifi", "on" if on else "off"]
    code, out = run(cmd)
    if code == 0:
        return f"Wi-Fi {'enabled' if on else 'disabled'}"
    return f"Wi-Fi error: {out}" if out else "Wi-Fi command failed"

def handle_bluetooth(on: bool):
    # Önce bluetoothctl, sonra rfkill ile dene
    code, out = run(["bluetoothctl", "power", "on" if on else "off"]) 
    if code == 0:
        return f"Bluetooth {'enabled' if on else 'disabled'}"
    # fallback
    code, out = run(["rfkill", "unblock" if on else "block", "bluetooth"]) 
    if code == 0:
        return f"Bluetooth {'enabled' if on else 'disabled'}"
    return f"Bluetooth error: {out}" if out else "Bluetooth command failed"

def handle_service(action: str, name_raw: str):
    if not SERVICES_ENABLED:
        return "Service control is disabled"
    name_key = (name_raw or "").strip().lower()
    svc = SERVICE_NAME_MAP.get(name_key, name_raw)
    if not svc:
        return "Missing service name"
    if svc.lower() not in ALLOWED_SERVICES:
        return f"Service not allowed: {svc}"

    # systemctl host erişimi için /run/systemd mount ve yeterli yetki gerekir
    if not os.path.exists("/run/systemd/system"):
        return "systemd not accessible in container (mount /run/systemd and enable pid: host)"

    if action not in {"start", "stop", "restart", "status"}:
        return "Invalid service action"

    code, out = run(["systemctl", action, svc], timeout=12)
    if code == 0:
        return out or f"Service {svc} {action} OK"
    return f"systemctl error: {out}" if out else "systemctl failed"

@app.post("/handle-intent")
def handle_intent():
    data = request.get_json(force=True, silent=True) or {}
    intent = (data.get("intent") or {}).get("name") or (data.get("intent") or {}).get("intentName")
    text = data.get("text") or data.get("input")
    session_id = data.get("sessionId") or data.get("session_id") or ""
    lang = data.get("lang") or data.get("language") or "en-US"
    if not intent:
        return jsonify({"speech": {"text": "No intent received"}})

    # Basit komutlar
    if intent in ALLOWED_COMMANDS:
        code, out = run(ALLOWED_COMMANDS[intent])
        out = (out or "Done").strip()[:500]
        return _respond_default(out, session_id, lang=lang)

    # Wi-Fi / Bluetooth
    if intent == "WifiOn":
        return _respond_default(handle_wifi(True), session_id, lang=lang)
    if intent == "WifiOff":
        return _respond_default(handle_wifi(False), session_id, lang=lang)
    if intent == "BluetoothOn":
        return _respond_default(handle_bluetooth(True), session_id, lang=lang)
    if intent == "BluetoothOff":
        return _respond_default(handle_bluetooth(False), session_id, lang=lang)

    # Servis yönetimi (opsiyonel)
    if intent in {"ServiceStart", "ServiceStop", "ServiceRestart", "ServiceStatus"}:
        svc = get_slot(data, "service")
        action = {
            "ServiceStart": "start",
            "ServiceStop": "stop",
            "ServiceRestart": "restart",
            "ServiceStatus": "status",
        }[intent]
        msg = handle_service(action, svc)
        if session_id:
            continue_session(session_id, "Başka bir servis işlemi?", intent_filter=None, lang=lang)
            return jsonify({
                "speech": {"text": msg},
                "siteId": MQTT_SITE_ID,
                "sessionId": session_id,
                "text": "Başka bir servis işlemi?",
                "continueSession": True,
                "session": {
                    "text": "Başka bir servis işlemi?",
                    "continueSession": True
                }
            })
        return jsonify({"speech": {"text": msg}})

    # Diğer durumlar: genel yanıt
    return _respond_default(f"Unhandled intent: {intent}", session_id, lang=lang)


@app.post("/intent-not-recognized")
def intent_not_recognized():
    """Called by rhasspy-remote-http-hermes when dialogueManager emits intentNotRecognized.
    Keep the session alive and politely ask to repeat.
    """
    data = request.get_json(force=True, silent=True) or {}
    session_id = data.get("sessionId") or data.get("session_id") or ""
    lang = data.get("lang") or data.get("language") or "tr-TR"
    prompt = DEFAULT_FALLBACK_PROMPT
    if lang.startswith("en") and DEFAULT_FALLBACK_PROMPT == "Tekrar eder misiniz?":
        prompt = "Could you please repeat?"


    return jsonify({
        "speech": {"text": prompt},
        "siteId": MQTT_SITE_ID,
        "sessionId": session_id,
        "text": prompt,
        "continueSession": True,
        "session": {
            "text": prompt,
            "continueSession": True
        }
    })

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5005)
