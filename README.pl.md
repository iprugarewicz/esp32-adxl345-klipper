# Akcelerometr ESP32-C6 ADXL345 do Klippera

[English](README.md) | **Polski**

Kompaktowy akcelerometr USB do samodzielnego wykonania, przeznaczony do kalibracji input shapingu. Wykorzystuje ESP32-C6 SuperMini oraz moduł ADXL345. Przekazuje dane do istniejącego mechanizmu pomiaru rezonansów Klippera za pomocą rozszerzenia w Pythonie, bez konieczności portowania całego firmware MCU Klippera na ESP32.

**Status: eksperymentalny prototyp przetestowany na rzeczywistym sprzęcie.** Odczyt danych przez USB, pomiar szumu nieruchomego czujnika, diagnostyczny pomiar rezonansów osi X oraz pełną kalibrację input shapingu obu osi X/Y sprawdzono na Enderze 3 Pro z ekstruderem Sprite Pro i Klipperem v0.13.0-649-g4767a8ed. Podczas pełnej kalibracji obudowa była tymczasowo zamocowana taśmą; wyników nie zweryfikowano jeszcze z docelowym sztywnym mocowaniem. Firmware ESP32 nie jest natywnym MCU Klippera, a rozszerzenie hosta szacuje synchronizację czasową urządzenia z hostem zamiast korzystać z natywnego mechanizmu Klippera. Projekt uchwytu zostanie udostępniony dopiero po jego weryfikacji.

## Funkcje

- ADXL345 w trybie pełnej rozdzielczości, zakres ±16 g, nominalna częstotliwość próbkowania 3200 Hz, SPI w trybie 3 przy 4 MHz.
- Cykliczny odczyt bufora FIFO czujnika w trybie stream i wysyłanie paczek próbek przez USB Serial/JTAG.
- Binarne ramki AXD1 (little-endian), numery sekwencyjne, znaczniki czasu MCU i CRC32.
- Wykrywanie brakujących i nakładających się sekwencji próbek, uszkodzonych ramek, przepełnienia i zapełnienia FIFO.
- Integracja z istniejącą analizą rezonansów oraz doborem input shapera w Klipperze.
- Port szeregowy USB czujnika otwierany jest tylko podczas pomiaru; drukarka może uruchomić się bez podłączonego modułu.
- Brak zmian w plikach śledzonych przez oryginalne repozytorium Klippera.

## Sprzęt

Przetestowano z ESP32-C6 SuperMini. Tabela zawiera numery GPIO, a nie fizyczne numery pinów złącza:

| ADXL345 | ESP32-C6 |
|---|---|
| VCC | 3,3 V |
| GND | GND |
| CS | GPIO20 |
| SDA / SDI / MOSI | GPIO14 |
| SDO / MISO | GPIO15 |
| SCL / SCLK | GPIO8 |
| INT1, INT2 | Niepodłączone (firmware odczytuje FIFO cyklicznie) |

Używaj sprzętu przystosowanego do 3,3 V. Rewizje płytek mogą się różnić; przed włączeniem zasilania sprawdź rzeczywisty pinout, zasilanie i połączenia USB. Zabezpiecz odkryte pola lutownicze przed zwarciem do elementów drukarki. W zależności od płytki C6, GPIO8 i GPIO15 mogą pełnić funkcję sterowania wbudowaną diodą lub pinów konfiguracyjnych (strapping). Wbudowana dioda RGB może reagować na sygnał zegara SPI na GPIO8. Na testowanej płytce podczas prób z GPIO9 (BOOT) SPI działało niestabilnie powyżej 150 kHz, dlatego użyto GPIO8. Po wykonaniu połączeń zweryfikuj uruchamianie po odłączeniu zasilania, możliwość wgrania firmware oraz poprawną komunikację SPI na swojej płytce.

### Konstrukcja kanapkowa

Przetestowany prototyp to kompaktowa **kanapka**: ESP32-C6 SuperMini i moduł ADXL345 są złożone plecami do siebie i zlutowane za pomocą krótkich połączeń. Gotowy moduł wymaga tylko jednego kabla USB do zasilania i transmisji danych; nie trzeba prowadzić osobnego przewodu SPI do hosta drukarki.

Zaizoluj zwrócone ku sobie powierzchnie PCB, zapewnij sztywne podparcie obu płytek w obudowie oraz odciążenie mechaniczne kabla USB. W drukarkach z ruchomym stołem stosuj osobne sztywne miejsca mocowania na głowicy (oś X) oraz stole (oś Y).

## 1. Wgraj firmware

Otwórz [firmware/esp32_adxl345/esp32_adxl345.ino](firmware/esp32_adxl345/esp32_adxl345.ino) w Arduino IDE z zainstalowanym pakietem płytek **esp32 by Espressif Systems**.

- Wybierz **ESP32C6 Dev Module**.
- Włącz **USB CDC On Boot**.
- Wgraj szkic, a następnie zamknij Serial Monitor.
- Podłącz akcelerometr do hosta Klippera z systemem Linux.

Znajdź jego stałą ścieżkę urządzenia szeregowego USB:

```bash
ls -l /dev/serial/by-id/
```

Wybierz urządzenie Espressif odpowiadające czujnikowi, a nie MCU drukarki.

## 2. Przeprowadź niezależny test odczytu danych

Sklonuj repozytorium na hoście Klippera:

```bash
git clone https://github.com/iprugarewicz/esp32-adxl345-klipper.git
cd esp32-adxl345-klipper
```

Skorzystaj z istniejącego środowiska wirtualnego Pythona Klippera (KIAUH zazwyczaj instaluje je w `~/klippy-env`) lub innego środowiska z pakietem pyserial:

```bash
PORT='/dev/serial/by-id/REPLACE_WITH_YOUR_ESP32_USB_DEVICE'
~/klippy-env/bin/python tools/receive_adxl.py "$PORT" --seconds 10 --csv adxl_test.csv
```

Zastąp przykładową ścieżkę rzeczywistą ścieżką urządzenia USB. Serial Monitor ani inny program odczytujący port nie powinien być otwarty równocześnie. Test nie powoduje ruchu drukarki. Oczekuj około 32 tys. próbek w 10 s, częstotliwości bliskiej 3200 Hz oraz braku brakujących lub nakładających się sekwencji, błędów CRC i flag FIFO. Firmware korzysta z nominalnej częstotliwości próbkowania ADXL345; zmierzona częstotliwość oscylatora może się nieco różnić. Opcjonalny plik CSV służy wyłącznie do diagnostyki i nie jest zsynchronizowany z ruchem drukarki.

## 3. Zainstaluj rozszerzenie Klippera

W katalogu repozytorium utwórz dowiązanie symboliczne. Jeśli w miejscu docelowym znajduje się już inny plik lub dowiązanie, sprawdź je i wykonaj kopię zapasową przed zastąpieniem:

```bash
ln -s "$PWD/klipper/esp32_accel.py" "$HOME/klipper/klippy/extras/esp32_accel.py"
grep -qxF '/klippy/extras/esp32_accel.py' "$HOME/klipper/.git/info/exclude" ||
  printf '%s\n' '/klippy/extras/esp32_accel.py' >> "$HOME/klipper/.git/info/exclude"
```

Ścieżki zakładają standardową instalację Klippera w katalogu domowym użytkownika. Jeśli używasz innego układu katalogów, dostosuj je. Lokalne wykluczenie Git pozwala uniknąć ostrzeżenia o nieśledzonym pliku bez modyfikowania plików śledzonych w oryginalnym repozytorium.

Dodaj poniższą sekcję do `printer.cfg`, używając własnej stałej ścieżki portu szeregowego:

```ini
[esp32_accel]
serial: /dev/serial/by-id/REPLACE_WITH_YOUR_ESP32_USB_DEVICE
rate: 3200
axes_map: x,y,z
```

Wykonaj `RESTART` w konsoli Klippera. Jeśli nowy moduł nie został wczytany, uruchom ponownie usługę Klippera i sprawdź jej log. Przetestuj nieruchomy czujnik:

```text
ESP_ACCEL_QUERY
```

Możesz również użyć `ACCELEROMETER_QUERY CHIP=esp32_accel` i `ACCELEROMETER_MEASURE CHIP=esp32_accel` (rozpoczęcie/zakończenie pomiaru). `ESP_ACCEL_STOP` przerywa aktywny pomiar czujnika, **nie** zatrzymuje ruchu drukarki.

Gdy zapytanie do czujnika działa, dodaj natywny tester rezonansów Klippera. Wybierz punkt pomiarowy bezpieczny dla swojej drukarki; poniższe współrzędne są przykładowe.

```ini
[resonance_tester]
accel_chip: esp32_accel
probe_points:
    110, 110, 20
```

Uruchom ponownie Klippera i wykonaj `MEASURE_AXES_NOISE` przy nieruchomym czujniku. W dotychczasowym pomiarze uzyskano około 16,7, 19,8 oraz 33,5 odpowiednio dla X/Y/Z.

## 4. Zmierz rezonanse

**Przejdź do pomiaru wyłącznie po zapewnieniu sztywnego, zaizolowanego elektrycznie mocowania, odciążenia przewodu i sprawdzeniu swobody ruchu drukarki.** Obserwuj drukarkę podczas pierwszego testu. Pomiary celowo wzbudzają drgania; zatrzymaj drukarkę, jeśli moduł się odczepi lub jego ruch stanie się niebezpieczny. Korzystaj z [oficjalnej instrukcji pomiaru rezonansów Klippera](https://www.klipper3d.org/Measuring_Resonances.html).

W drukarce z ruchomym stołem zamocuj czujnik na głowicy do pomiaru osi X, wykonaj bazowanie i rozpocznij pomiar. Ostrożny początkowy test diagnostyczny:

```text
G28
TEST_RESONANCES AXIS=X FREQ_END=50 ACCEL_PER_HZ=20
```

Ten ograniczony test służy tylko do sprawdzenia działania, a nie do pełnej kalibracji. Aby skalibrować drukarkę z użyciem sztywnego mocowania, wykonaj `SHAPER_CALIBRATE AXIS=X`, przenieś czujnik na stół, wykonaj `SHAPER_CALIBRATE AXIS=Y`, przeanalizuj wyniki i wprowadź `SAVE_CONFIG`. Przed przeniesieniem czujnika upewnij się, że drukarka znajduje się w bezpiecznym stanie. Nie polegaj na tymczasowym mocowaniu wykorzystującym wyłącznie taśmę lub piankę podczas docelowej kalibracji.

## Aktualizacje i rozwiązywanie problemów

Standardowe aktualizacje Klippera przez Git nie wymagają utrzymywania forka: plik źródłowy rozszerzenia znajduje się poza oryginalnym repozytorium. Po aktualizacji sprawdź, czy dowiązanie nadal istnieje, i powtórz odczyt czujnika oraz pomiar szumu:

```bash
readlink -e ~/klipper/klippy/extras/esp32_accel.py
```

Jeśli ponowna instalacja usunie dowiązanie, utwórz je ponownie. Nie ma gwarancji stabilności wewnętrznego API akcelerometrów Klippera we wszystkich wersjach. Jeśli aktualizacja spowoduje niezgodność, usuń lub zakomentuj obie dodane sekcje konfiguracji, aby przywrócić działanie drukarki, i zgłoś wersję Klippera oraz błąd z logu. Nie pozostawiaj przykładowej ścieżki USB ani odwołania do niedostępnego modułu w `printer.cfg`.

Jeśli własny port szeregowy nie jest dostępny, sprawdź ścieżkę urządzenia, uprawnienia, kabel USB oraz czy port nie został otwarty przez inny program. Zacznij od niezależnego testu odczytu danych. Jeśli pojawiają się utracone ramki, flagi FIFO lub błędy CRC, nie kalibruj drukarki do czasu usunięcia problemu.

## Struktura repozytorium

```
firmware/esp32_adxl345/esp32_adxl345.ino
klipper/esp32_accel.py
tools/receive_adxl.py
config/esp32_accel.cfg
docs/protocol.md
tests/test_protocol.py
```

Uruchom testy syntetyczne hosta (podłączona drukarka nie jest wymagana):

```bash
python3 -m unittest discover -s tests -v
```

## Walidacja

- Niezależny pomiar przez 10 s: 32 465 próbek, oszacowana częstotliwość 3186,78 Hz, brak brakujących lub nakładających się sekwencji próbek, błędów CRC i flag FIFO.
- Natywne zapytanie w Klipperze: 3197 próbek, oszacowana częstotliwość 3197,32 Hz, brak raportowanych problemów z transmisją i FIFO.
- Pomyślnie wykonano `MEASURE_AXES_NOISE` oraz ograniczony `TEST_RESONANCES` osi X. Z tymczasowym mocowaniem zaobserwowano szeroki pik w okolicy 38–39 Hz.
- Wykonano pełną kalibrację `SHAPER_CALIBRATE` obu osi X i Y przy module w obudowie, tymczasowo zamocowanej taśmą. Klipper zalecił 3HUMP_EI dla X przy 69,0 Hz (przewidywane pozostałe drgania 0,5%, sugerowany limit przyspieszenia 3200 mm/s²) oraz MZV dla Y przy 38,6 Hz (przewidywane pozostałe drgania po zaokrągleniu 0,0%, sugerowany limit przyspieszenia 4400 mm/s²). Oba ustawienia zapisano w `printer.cfg`. Są to wyniki konkretnej drukarki i tymczasowego mocowania, a nie uniwersalne zalecenia.
- Nie zweryfikowano jeszcze docelowego mocowania, długotrwałej pracy ani zgodności po aktualizacjach Klippera. Projekt nie oferuje natywnej synchronizacji zegarów Klippera.

Firmware i narzędzia hosta udostępniono na licencji GPL-3.0-or-later; zobacz [LICENSE](LICENSE). Zachęcam do rozwijania projektu, szczególnie do testów różnych konfiguracji sprzętowych i zgłaszania zgodności z wersjami Klippera.
