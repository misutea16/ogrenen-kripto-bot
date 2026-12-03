"""ÖĞRENEN BOT — KURULUM KONTROLÜ (hiç emir göndermez, Binance'e bağlanmaz).

kontrol.bat ile çalıştır. Şunlara bakar:
  1) Gerekli Python paketleri kurulu mu
  2) anahtarlar.txt'de gerekli satırlar VAR MI (anahtarların kendisini ekrana YAZMAZ)
  3) Windows Görev Zamanlayıcı'da her gün 22:03 görevi (OgrenenBotTalimat) kurulu mu, son çalışması ne zaman
  4) Son talimat ne zaman oluşmuş
  5) (isteğe bağlı) Telegram'a deneme mesajı
"""
import os
import subprocess

os.chdir(os.path.dirname(os.path.abspath(__file__)))

TAMAM, SORUN = "[ TAMAM ]", "[ SORUN ]"


def paketler():
    eksik = []
    for p in ("ccxt", "pandas", "numpy", "requests"):
        try:
            __import__(p)
        except ImportError:
            eksik.append(p)
    if eksik:
        print(f"{SORUN} Eksik paket: {', '.join(eksik)}  ->  pip install -r requirements.txt")
    else:
        print(f"{TAMAM} Python paketleri kurulu")
    return not eksik


def anahtar_satirlari():
    a = {}
    if os.path.exists("anahtarlar.txt"):                 # calistir.anahtar_oku ile aynı (değerler ekrana yazılmaz)
        for satir in open("anahtarlar.txt", encoding="utf-8-sig"):
            if "=" in satir and not satir.strip().startswith("#"):
                k, v = satir.split("=", 1)
                if v.strip():
                    a[k.strip()] = v.strip().strip('"').strip("'")
    ok = True
    for k, aciklama in [("GERCEK_API_KEY", "Binance (sadece okuma) anahtarı"),
                        ("GERCEK_API_SECRET", "Binance gizli anahtarı")]:
        if a.get(k):
            print(f"{TAMAM} {aciklama} var")
        else:
            print(f"{SORUN} {aciklama} yok ({k}=...)")
            ok = False
    if a.get("TELEGRAM_TOKEN"):
        print(f"{TAMAM} Telegram anahtarı var" + ("" if a.get("TELEGRAM_CHAT_ID") else
              " (sohbet numarası henüz yok: Telegram'da botuna 'merhaba' yaz, sonra deneme mesajı gönder)"))
    else:
        print(f"{SORUN} Telegram ayarlı değil -> talimat telefonuna kendiliğinden GELMEZ.\n"
              f"          Kurulum: Telegram'da @BotFather > /newbot > verdiği anahtarı anahtarlar.txt'ye\n"
              f"          TELEGRAM_TOKEN=... diye ekle, sonra kendi botuna 'merhaba' yaz.")
    return ok, a


def gorev():
    if os.name != "nt":
        print("        (Görev kontrolü sadece Windows'ta)")
        return True
    try:
        r = subprocess.run(["schtasks", "/query", "/tn", "OgrenenBotTalimat", "/v", "/fo", "LIST"],
                           capture_output=True, timeout=30)
    except Exception as e:
        print(f"{SORUN} Görev Zamanlayıcı okunamadı: {e}")
        return False
    yazi = None
    for kod in ("oem", "mbcs", "utf-8"):
        try:
            yazi = r.stdout.decode(kod)
            break
        except Exception:
            continue
    if r.returncode != 0 or not yazi:
        print(f"{SORUN} Her gün 22:03 görevi KURULU DEĞİL -> otomatik_kur.bat'ı çalıştır\n"
              f"          (yoksa her akşam manuel.bat'ı kendin açman gerekir).")
        return False
    print(f"{TAMAM} Her gün 22:03 görevi kurulu (OgrenenBotTalimat)")
    anahtar = ("last run", "last result", "next run", "status", "son çalış", "son sonuç", "sonraki çalış", "durum",
               "çalıştırma zamanı", "sonuç")
    for satir in yazi.splitlines():
        if any(k in satir.lower() for k in anahtar):
            print("          " + satir.strip())
    print("          (Son sonuç 0 = başarılı. Uyandırma için: Denetim Masası > Güç Seçenekleri > Gelişmiş >\n"
          "           Uyku > 'Uyandırma zamanlayıcılarına izin ver' = Etkin. Bilgisayarı KAPATMA, uykuya al.)")
    return True


def son_talimat():
    yol = os.path.join("durum", "manuel_talimat.txt")
    if not os.path.exists(yol):
        print(f"{SORUN} Henüz talimat dosyası yok -> manuel.bat'ı çalıştır")
        return False
    with open(yol, encoding="utf-8") as f:
        ilk = f.readline().strip()
    import datetime as dt
    yas = (dt.datetime.now() - dt.datetime.fromtimestamp(os.path.getmtime(yol))).total_seconds() / 3600
    durum = TAMAM if yas < 30 else SORUN
    print(f"{durum} Son talimat: \"{ilk}\" ({yas:.0f} saat önce)")
    return yas < 30


def telegram_dene(a):
    if not a.get("TELEGRAM_TOKEN"):
        return
    try:
        cevap = input("\nTelegram'a deneme mesajı gönderilsin mi? (E/H): ").strip().lower()
    except EOFError:
        return
    if cevap != "e":
        return
    import manuel
    if manuel.telegram_gonder("Öğrenen bot: deneme mesajı. Bunu görüyorsan günlük talimat telefonuna gelecek.", a):
        print(f"{TAMAM} Telegram mesajı gönderildi, telefonuna bak.")
    else:
        print(f"{SORUN} Telegram mesajı gönderilemedi (yukarıdaki açıklamaya bak).")


if __name__ == "__main__":
    print("ÖĞRENEN BOT — KURULUM KONTROLÜ\n")
    paketler()
    ok, a = anahtar_satirlari()
    gorev()
    son_talimat()
    telegram_dene(a)
    print("\nBitti. [ SORUN ] satırı yoksa her şey hazır.")
