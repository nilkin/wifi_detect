# wifi_detect

WiFi siqnalının gücünə (RSSI) görə evdə hərəkət olub-olmadığını təxmin edir.
Adamın yerini və sayını müəyyən etmir.

Simulyasiya: https://nilkin.github.io/wifi_detect/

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
