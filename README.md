# Rhasspy Docker ile Hızlı Başlangıç

Bu depo, Rhasspy'yi Docker Compose ile hızlıca ayağa kaldırmak için bir iskelet içerir.

## Başlatma

```bash
docker compose -f docker-compose.yml up -d
```

Arayüz: http://localhost:12101

İlk açılışta profil `en` (İngilizce) olarak gelir. Arayüzden dili ve bileşenleri (Wake word, STT, TTS, Intent) değiştirebilirsiniz. Türkçe desteği için uygun bileşenleri seçip profili değiştirin.

## Mikrofon/Ses (Opsiyonel)

- ALSA: `docker-compose.yml` içindeki `devices: - /dev/snd` ve `group_add: - audio` satırlarını açın.
- PulseAudio: Yorum satırındaki `PULSE_SERVER` ortam değişkenini ve volume eşlemesini açın.

Kullanıcıyı `audio` grubuna eklemeniz gerekebilir:
```bash
sudo usermod -aG audio $USER
```
Çıkış yapıp tekrar girin.

### Windows + WSL2 + Docker Desktop’ta Ses

WSL2 ortamında ALSA (`/dev/snd`) tipik olarak erişilebilir değildir. En pratik yöntem PulseAudio kullanmaktır.

İki seçenekten birini seçin:

1) WSLg (önerilen, Windows 11 veya Microsoft Store’dan WSL):
- `docker-compose.yml` içinde Rhasspy servisine şu satırları açın:
	- `environment: PULSE_SERVER=unix:/tmp/pulseaudio.socket`
	- `volumes: /mnt/wslg/PulseServer:/tmp/pulseaudio.socket`
	- Örnek blok dosyada yorum satırı olarak hazırdır; yorumdan çıkarın.

2) Windows’ta PulseAudio (TCP 4713):
- Windows’a PulseAudio kurun ve `module-native-protocol-tcp`’yi açın (gerekirse `auth-anonymous=1` veya IP ACL).
- `docker-compose.yml` içinde şu satırı açın:
	- `environment: PULSE_SERVER=tcp:host.docker.internal:4713`
- `extra_hosts` kısmı dosyada zaten ayarlı: `host.docker.internal:host-gateway`.

Değişikliklerden sonra yeniden başlatın:
```bash
docker compose up -d
```

Hızlı test (opsiyonel):
```bash
# Konteynere girin
docker exec -it rhasspy bash
# PulseAudio bilgisi
pactl info || pacmd info
# Test ses çalma (araç mevcutsa)
paplay /usr/share/sounds/alsa/Front_Center.wav || true
```

Notlar:
- Windows’ta Mikrofon erişim izninin açık olduğundan emin olun (Ayarlar > Gizlilik > Mikrofon).
- WSLg seçeneğinde ek çerez (cookie) kopyalama gerekmez; TCP yönteminde PulseAudio yapılandırmasına göre gerekebilir.

## Durdurma/Kaldırma

```bash
docker compose down
```

## Türkçe Profil ve STT (Vosk)

- Profili seçmek için `RHP_PROFILE` ortam değişkenini kullanın. Varsayılan `en`.
- Türkçe için `profiles/tr` eklendi. Vosk Türkçe modelini indirin ve `profiles/tr/vosk/model/` altına çıkarın (örn. `vosk-model-small-tr-0.3`).

Adımlar:

1) Modeli yerleştirin: `profiles/tr/vosk/model/vosk-model-small-tr-0.3`
2) TR profiliyle başlatın:
	```bash
	RHP_PROFILE=tr docker compose up -d --build
	```
3) Web UI (12101) üzerinden wake word ve diğer ayarları doğrulayın.

Not: TTS şu an flite (İngilizce). Türkçe TTS için Larynx/Coqui gibi bir motor eklenebilir.
