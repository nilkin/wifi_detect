# wifi_detect

WiFi siqnalının gücünə (RSSI) görə evdə hərəkət olub-olmadığını təxmin edir.
Adamın yerini və sayını müəyyən etmir.

Simulyasiya: https://nilkin.github.io/wifi_detect/

## Otaq radarı

https://nilkin.github.io/wifi_detect/radar.html

Otaqda hərəkət edənlərin yerini, istiqamətini və sürətini planda göstərir. Radar qoşulmayanda
simulyasiya işləyir. Real ölçmə üçün **HLK-LD2450** radar modulu və **ESP32** lövhəsi lazımdır.

1. Modulu ESP32-yə qoş:

   | LD2450 | ESP32 (WROOM-32) |
   |---|---|
   | 5V | 5V (VIN) |
   | GND | GND |
   | TX | GPIO16 |
   | RX | GPIO17 |

2. Arduino IDE-də `firmware/ld2450_bridge/ld2450_bridge.ino` faylını lövhəyə yüklə, sonra
   Serial Monitor-u bağla.
3. ESP32 kompüterə qoşulu qalsın. Radar səhifəsini kompüterdə **Chrome** və ya **Edge** ilə aç,
   "Radarı qoş (USB)" bas və portu seç.
4. "Planı redaktə et" ilə divarları çək, radarı öz yerinə apar və istiqamətini düzəlt.
   Sağa gedəndə nöqtə sola gedirsə, "Sol və sağı çevir" seç.

Modulu 1–1.5 m hündürlükdə, **qısa tərəfi üstündə**, otağın ortasına baxan vəziyyətdə qoy.
Məhdudiyyətlər: eyni anda ən çox 3 obyekt, təxminən 6 m, divar arxası görünmür, tərpənməyən
adam itə bilər, adam və heyvan ayırd edilmir. Təhlükəsizlik sistemi kimi istifadə etmə.

## Android telefonda real ölçmə

Brauzer WiFi siqnalını oxuya bilmir, ona görə proqram Termux-da işləyir.

1. [F-Droid](https://f-droid.org)-dan **Termux** və **Termux:API** tətbiqlərini quraşdır.
   İkisi də eyni yerdən olmalıdır, Play Store-dakı Termux ilə qarışdırma.
2. Telefonu WiFi-a qoş, Termux-u aç və yaz:

   ```
   pkg install python termux-api curl
   curl -O https://raw.githubusercontent.com/nilkin/wifi_detect/main/wifi_hereket.py
   termux-wake-lock
   python wifi_hereket.py
   ```

   İcazə istəsə, ver.
3. Telefonun brauzerində aç: http://127.0.0.1:8765
4. Telefonu routerdən bir neçə metr aralıda **tərpənməz** yerə qoy, ekranı açıq saxla və
   kalibrasiya bitənə qədər (təxminən 1 dəqiqə) evdə hərəkət etmə.

Android siqnalı bir neçə saniyədən bir yeniləyir. Ona görə telefon laptopdan yavaş
reaksiya verir və tez keçən hərəkəti buraxa bilər. Telefonu əlində tutsan, öz hərəkətin ölçülər.

Dayandırmaq: Ctrl+C, sonra `termux-wake-unlock`.

## Linux kompüterdə

```
python3 wifi_hereket.py          # real siqnal
python3 wifi_hereket.py --demo   # simulyasiya
```

Sonra brauzerdə: http://127.0.0.1:8765

## iPhone

iPhone tətbiqlərə və brauzerə siqnalın gücünü vermir, orada yalnız simulyasiya işləyir.
