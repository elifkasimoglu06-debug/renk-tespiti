import platform
import time
from datetime import datetime
import cv2
import numpy as np
import serial
from tinydb import Query, TinyDB

# ================= AYARLAR =================
SERIAL_PORT = "COM8"      # STM32 ST-Link VCP portunu buraya yaz (örn: COM3, COM4)
BAUD_RATE = 115200
CAMERA_INDEX = 0          # Bilgisayarın kendi dahili kamerası için genelde 0'dır
MIN_AREA = 2500           # Gürültüyü önlemek için minimum kontur alanı (piksel^2)
SEND_INTERVAL = 0.25      # STM32'ye komut gönderme aralığı (saniye)

# ================= NoSQL (TinyDB) =================
db = TinyDB("renk_veritabani.json")
renk_tablosu = db.table("algilanan_renkler")
RenkQuery = Query()

# ================= SERİ PORT BAĞLANTISI =================
try:
    ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=0.1)
    time.sleep(2)
    print(f"[OK] {SERIAL_PORT} ({BAUD_RATE} baud) bağlandı.")
except serial.SerialException as e:
    ser = None
    print(f"[UYARI] Seri port açılamadı ({e}). Test modunda devam ediliyor.")

# ================= HSV RENK ARALIKLARI =================
COLOR_RANGES = {
    "GREEN": {
        "tr_name": "Yeşil",
        "bgr": (0, 200, 0),
        "ranges": [(np.array([35, 70, 60]), np.array([85, 255, 255]))],
    },
    "BLUE": {
        "tr_name": "Mavi",
        "bgr": (255, 0, 0),
        "ranges": [(np.array([90, 80, 60]), np.array([130, 255, 255]))],
    },
    "PURPLE": {
        "tr_name": "Mor",
        "bgr": (200, 0, 200),
        "ranges": [(np.array([131, 70, 60]), np.array([165, 255, 255]))],
    },
    "RED": {
        "tr_name": "Kırmızı",
        "bgr": (0, 0, 255),
        "ranges": [
            (np.array([0, 120, 80]), np.array([10, 255, 255])),
            (np.array([170, 120, 80]), np.array([180, 255, 255])),
        ],
    },
}


def nosql_kaydet_ve_oku(color_code: str, tr_name: str, area: int) -> int:
    """Algılanan rengi TinyDB'ye kaydeder ve o renge ait kayıt sayısını okur."""
    kayit = {
        "color_code": color_code,
        "color_name": tr_name,
        "area": int(area),
        "timestamp": datetime.now().isoformat(timespec="seconds"),
    }
    renk_tablosu.insert(kayit)
    eslesenler = renk_tablosu.search(RenkQuery.color_code == color_code)
    return len(eslesenler)


def stm32_gonder(cmd: str):
    """Renk komutunu STM32'ye UART üzerinden gönderir."""
    if ser and ser.is_open:
        ser.write(f"{cmd}\n".encode("utf-8"))


def kamerayi_ac(index: int):
    """Bilgisayarın dahili kamerasını açar."""
    if platform.system() == "Windows":
        cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if cap.isOpened():
            return cap
        cap.release()
    return cv2.VideoCapture(index)


def main():
    cap = kamerayi_ac(CAMERA_INDEX)
    if not cap.isOpened():
        print("[HATA] Dahili kamera açılamadı! Kamera gizlilik izinlerini kontrol et.")
        return

    print("Dahili kamera açıldı. Çıkmak için görüntü penceresindeyken 'q' tuşuna bas.")
    last_send_time = 0.0
    last_logged_color = None
    kernel = np.ones((5, 5), np.uint8)

    while True:
        ret, frame = cap.read()
        if not ret:
            print("[HATA] Kameradan kare okunamadı.")
            break

        # Ayna görüntüsü hissi için yatay çevirme (isteğe bağlı, kullanım kolaylığı sağlar)
        frame = cv2.flip(frame, 1)

        blurred = cv2.GaussianBlur(frame, (9, 9), 0)
        hsv = cv2.cvtColor(blurred, cv2.COLOR_BGR2HSV)

        best_color_code = "NONE"
        best_tr_name = "Beyaz (Renk Yok)"
        best_area = 0
        best_box = None
        best_bgr = (255, 255, 255)

        for code, info in COLOR_RANGES.items():
            combined_mask = np.zeros(hsv.shape[:2], dtype=np.uint8)

            for lower, upper in info["ranges"]:
                mask = cv2.inRange(hsv, lower, upper)
                combined_mask = cv2.bitwise_or(combined_mask, mask)

            combined_mask = cv2.morphologyEx(combined_mask, cv2.MORPH_OPEN, kernel)
            combined_mask = cv2.morphologyEx(combined_mask, cv2.MORPH_DILATE, kernel)

            contours, _ = cv2.findContours(
                combined_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )

            for cnt in contours:
                area = cv2.contourArea(cnt)
                if area >= MIN_AREA and area > best_area:
                    best_area = area
                    best_color_code = code
                    best_tr_name = info["tr_name"]
                    best_box = cv2.boundingRect(cnt)
                    best_bgr = info["bgr"]

        if best_box is not None:
            x, y, w, h = best_box
            cv2.rectangle(frame, (x, y), (x + w, y + h), best_bgr, 2)
            cv2.putText(
                frame,
                f"{best_tr_name} ({best_color_code})",
                (x, max(y - 10, 20)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                best_bgr,
                2,
            )
        else:
            cv2.putText(
                frame,
                "Renk Yok -> BEYAZ LED",
                (15, 30),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (255, 255, 255),
                2,
            )

        now = time.time()
        if now - last_send_time >= SEND_INTERVAL:
            stm32_gonder(best_color_code)
            last_send_time = now

            if best_color_code != "NONE" and best_color_code != last_logged_color:
                count = nosql_kaydet_ve_oku(best_color_code, best_tr_name, best_area)
                print(
                    f"[NoSQL] Kayıt: {best_tr_name} | Toplam: {count} | Komut: {best_color_code}"
                )
                last_logged_color = best_color_code
            elif best_color_code == "NONE":
                last_logged_color = None

        cv2.imshow("Dahili Kamera - STM32F446RE Renk Algilama", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cap.release()
    cv2.destroyAllWindows()
    if ser and ser.is_open:
        ser.close()


if __name__ == "__main__":
    main()