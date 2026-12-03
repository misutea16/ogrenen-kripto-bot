"""Bot durumunu diske kaydeder. Bilgisayar kapansa bile kaldığı yerden devam eder."""
import json
import os
import tempfile

KLASOR = "durum"


def yol(mod: str) -> str:
    return os.path.join(KLASOR, f"{mod}_durum.json")


def yukle(mod: str):
    p = yol(mod)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def kaydet(mod: str, durum: dict):
    """Atomik yazma: yarıda kesilirse eski dosya bozulmaz."""
    os.makedirs(KLASOR, exist_ok=True)
    fd, gecici = tempfile.mkstemp(dir=KLASOR, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(durum, f, ensure_ascii=False, indent=2, default=str)
    os.replace(gecici, yol(mod))


# ---------------------------------------------------------------- tek kopya + günlük dosyası
_KILITLER = []


def tek_kopya(ad: str) -> bool:
    """Aynı bot aynı klasörde ikinci kez açılırsa False döner (çift emir / durum dosyası çakışması olmasın).
    Kilit, bot kapanınca (çökse bile) işletim sistemi tarafından kendiliğinden bırakılır."""
    os.makedirs(KLASOR, exist_ok=True)
    f = open(os.path.join(KLASOR, f"{ad}.calisiyor"), "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return False
    _KILITLER.append(f)   # dosya açık kaldıkça kilit sürer
    return True


def log_dosyasi(yol: str, en_fazla=2_000_000, yedek=3):
    """Büyüyünce kendini döndüren günlük dosyası: en fazla ~2 MB; eskiler .1 .2 .3 olarak saklanır.
    Windows'ta dosya başka bir programda açık olduğu için döndürülemezse bot çalışmaya ve yazmaya devam eder."""
    from logging.handlers import RotatingFileHandler

    class _Donen(RotatingFileHandler):
        def doRollover(self):
            try:
                super().doRollover()
            except OSError:
                self.maxBytes = 0          # bu oturumda döndürme yapılmaz, dosyaya eklemeye devam
                if self.stream is None:
                    self.stream = self._open()

    return _Donen(yol, maxBytes=en_fazla, backupCount=yedek, encoding="utf-8")
