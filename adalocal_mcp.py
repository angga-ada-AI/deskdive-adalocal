"""Pembungkus MCP adaLOCAL "Kendali Desktop" (DeskDive) — hanya pustaka standar Python.

Ditulis ke folder app oleh aksi `tulis` pemasang. Dijalankan adaCODE App SATU PROSES PER PANGGILAN
(`mcp_klien.rs`), jadi keadaan yang harus bertahan disimpan di DAEMON DeskDive (sesi & envelope tetap sah antar
proses — terbukti 22 Des 2026) dan di berkas folder kerja (prosedur & pekerjaan).

Alat yang ditambahkan di atas DeskDive (hasil uji 22 Des 2026, docs/riset-deskdive.md):
  - prosedur_simpan / prosedur_daftar / prosedur_putar / prosedur_status / prosedur_hentikan:
    rekam sekali (AI melihat layar), PUTAR ULANG TANPA AI — sidik judul jendela per langkah + bukti berkas di disk.
    Putar = proses LATAR → hasil `status: berjalan` + `pantau` (pola Nod global agentic #380).
  - fokus_app: pindahkan fokus ke jendela app lewat Windows (SetForegroundWindow) — tanpa input sintetis, jadi tak
    memicu rem darurat DeskDive (klik judul gagal 13x di uji 22 Des, cara ini 13/13).
  - Resume otomatis berbasis ATURAN (bukan alat model): hanya jeda `physical_takeover`/`external_input` + pemilik PC
    diam >= IDLE_DTK detik. Jeda `operator` (pemilik menekan Pause) atau Stop TIDAK PERNAH dilepas otomatis —
    `session resume` DeskDive juga melepas Stop, jadi aturan ini wajib (butuh DeskDive >= 0.4.2: `pause_cause`).
`session_resume` DeskDive TIDAK diteruskan ke model.

  python adalocal_mcp.py <folder_kerja>          server MCP stdio
  python adalocal_mcp.py --check                 periksa binari + daemon
  python adalocal_mcp.py --pelari <berkas.json>  (internal) pelaksana putar prosedur di latar
"""
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

FOLDER_APP = Path(__file__).resolve().parent
EXE = FOLDER_APP / "app" / "deskdive.exe"
IDLE_DTK = 8
TANPA_JENDELA = 0x08000000
DETACHED = 0x00000008
ALAT_DISEMBUNYIKAN = {"session_resume"}
RE_NAMA = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
MAKS_LANGKAH = 40
MAKS_ULANG = 500
# SATU FOLDER: DeskDive menaruh setelan, kunci proses & IPC di ~/.config/deskdive (std::env::home_dir =
# USERPROFILE di Windows). Semua pemanggilan deskdive.exe memakai rumah = <folder app>/data, jadi Hapus/Setel
# ulang app benar-benar bersih dan DeskDive lain milik pengguna (bila ada) tak tercampur.
DATA = FOLDER_APP / "data"
ENV_DD = {**os.environ, "USERPROFILE": str(DATA), "HOME": str(DATA)}


def kerja_dir(akar):
    d = Path(akar) / "deskdive"
    (d / "prosedur").mkdir(parents=True, exist_ok=True)
    (d / "pekerjaan").mkdir(parents=True, exist_ok=True)
    return d


# ── DeskDive CLI & daemon ──────────────────────────────────────────────────────────────────────────────
def cli(*args, batas=20):
    try:
        p = subprocess.run([str(EXE), *args, "--json"], capture_output=True, text=True, timeout=batas, env=ENV_DD,
                           creationflags=TANPA_JENDELA)
        return p.returncode, (p.stdout or "").strip()
    except Exception as e:  # noqa: BLE001 — galat apa pun = daemon tak terjangkau
        return 99, str(e)


def status_sesi():
    kode, out = cli("session", "status")
    if kode != 0:
        return None
    try:
        return json.loads(out)["status"]["session"]
    except Exception:  # noqa: BLE001
        return None


def pastikan_daemon():
    DATA.mkdir(parents=True, exist_ok=True)
    if cli("daemon", "status")[0] == 0:
        return True
    cli("daemon", "start", batas=30)
    for _ in range(20):
        time.sleep(0.5)
        if cli("daemon", "status")[0] == 0:
            return True
    return False


class DeskDive:
    """Satu klien MCP ke `deskdive mcp` (menempel ke daemon lewat IPC)."""

    def __init__(self):
        self.p = subprocess.Popen([str(EXE), "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, encoding="utf-8", creationflags=TANPA_JENDELA, env=ENV_DD)
        self.id = 0
        self.minta("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "adalocal-kendali-desktop", "version": "1"}})
        self.p.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        self.p.stdin.flush()

    def minta(self, metode, params=None):
        self.id += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.id, "method": metode, "params": params or {}}) + "\n")
        self.p.stdin.flush()
        while True:
            baris = self.p.stdout.readline()
            if not baris:
                raise RuntimeError("DeskDive berhenti")
            try:
                j = json.loads(baris)
            except ValueError:
                continue
            if j.get("id") == self.id:
                return j

    def alat(self, nama, argumen):
        return self.minta("tools/call", {"name": nama, "arguments": argumen})

    def tutup(self):
        try:
            self.p.kill()
        except Exception:  # noqa: BLE001
            pass


def teks_hasil(r):
    try:
        return json.loads(next(c["text"] for c in r["result"]["content"] if c.get("type") == "text"))
    except Exception:  # noqa: BLE001
        return {}


def paused(r):
    return "error" in r and "paused" in json.dumps(r["error"])


# ── Windows: fokus jendela, kotak jendela, lama diam ───────────────────────────────────────────────────
u32 = ctypes.WinDLL("user32", use_last_error=True) if os.name == "nt" else None
k32 = ctypes.WinDLL("kernel32") if os.name == "nt" else None
if u32:
    for _f in ("GetForegroundWindow", "GetWindow"):
        getattr(u32, _f).restype = wintypes.HWND
    u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    for _f in ("IsIconic", "IsWindowVisible", "BringWindowToTop", "SetForegroundWindow", "GetWindowTextLengthW"):
        getattr(u32, _f).argtypes = [wintypes.HWND]
    u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]


class _LII(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_dtk():
    lii = _LII(ctypes.sizeof(_LII), 0)
    if not u32.GetLastInputInfo(ctypes.byref(lii)):
        return 0.0
    return ((k32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000.0


def _judul(h):
    n = u32.GetWindowTextLengthW(h)
    b = ctypes.create_unicode_buffer(n + 1)
    u32.GetWindowTextW(h, b, n + 1)
    return b.value


def _pid_proses(nama):
    nama = nama.lower().removesuffix(".exe") + ".exe"
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH", "/FI", f"IMAGENAME eq {nama}"], capture_output=True,
                         text=True, creationflags=TANPA_JENDELA).stdout
    return {int(m.group(1)) for m in re.finditer(r'^"[^"]+","(\d+)"', out, re.M)}


def jendela_proses(nama):
    """Jendela utama terlihat & berjudul milik proses `nama` (mis. 'shotcut')."""
    pids = _pid_proses(nama)
    hasil = []
    PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def tiap(h, _):
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value in pids and u32.IsWindowVisible(h) and not u32.GetWindow(h, 4) and _judul(h):
            hasil.append(h)
        return True

    u32.EnumWindows(PROC(tiap), 0)
    return hasil[0] if hasil else None


def fokus_jendela(h):
    if u32.IsIconic(h):
        u32.ShowWindow(h, 9)
    fg = u32.GetForegroundWindow()
    a = u32.GetWindowThreadProcessId(fg, None)
    b = u32.GetWindowThreadProcessId(h, None)
    me = k32.GetCurrentThreadId()
    u32.AttachThreadInput(me, a, True)
    u32.AttachThreadInput(me, b, True)
    u32.BringWindowToTop(h)
    ok = bool(u32.SetForegroundWindow(h))
    u32.AttachThreadInput(me, a, False)
    u32.AttachThreadInput(me, b, False)
    time.sleep(0.15)
    return ok, _judul(u32.GetForegroundWindow())


def titik_jendela(h, fx, fy):
    """Titik relatif jendela (0..1) → koordinat ternormalisasi desktop virtual (format DeskDive)."""
    r = wintypes.RECT()
    u32.GetWindowRect(h, ctypes.byref(r))
    vx, vy = u32.GetSystemMetrics(76), u32.GetSystemMetrics(77)
    vw, vh = u32.GetSystemMetrics(78), u32.GetSystemMetrics(79)
    px = r.left + fx * (r.right - r.left)
    py = r.top + fy * (r.bottom - r.top)
    return {"x": round((px - vx) / vw, 5), "y": round((py - vy) / vh, 5)}


# ── Prosedur ───────────────────────────────────────────────────────────────────────────────────────────
def validasi_prosedur(a):
    nama = str(a.get("nama", ""))
    if not RE_NAMA.match(nama):
        raise ValueError("nama: huruf kecil/angka/-/_ (maks 41)")
    proses = str(a.get("proses", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9._ -]{1,60}", proses):
        raise ValueError("proses: nama program app (mis. 'shotcut')")
    langkah = a.get("langkah")
    if not isinstance(langkah, list) or not 1 <= len(langkah) <= MAKS_LANGKAH:
        raise ValueError(f"langkah: 1–{MAKS_LANGKAH} butir")
    bersih = []
    for i, l in enumerate(langkah, 1):
        if not isinstance(l, dict) or not str(l.get("sidik", "")).strip():
            raise ValueError(f"langkah {i}: wajib `sidik` (teks yang harus ada di judul jendela aktif)")
        b = {"sidik": str(l["sidik"])[:120], "sidik_cara": l.get("sidik_cara", "memuat"),
             "jeda_ms": max(0, min(int(l.get("jeda_ms", 300)), 60000))}
        if b["sidik_cara"] not in ("memuat", "sama", "akhiran"):
            raise ValueError(f"langkah {i}: sidik_cara = memuat|sama|akhiran")
        jenis = [k for k in ("klik_jendela", "kunci", "ketik") if k in l]
        if len(jenis) != 1:
            raise ValueError(f"langkah {i}: tepat satu dari klik_jendela {{x,y 0..1}} | kunci [..] | ketik '..'")
        if jenis[0] == "klik_jendela":
            x, y = float(l["klik_jendela"]["x"]), float(l["klik_jendela"]["y"])
            if not (0 <= x <= 1 and 0 <= y <= 1):
                raise ValueError(f"langkah {i}: klik_jendela relatif jendela, 0..1")
            b["klik_jendela"] = {"x": x, "y": y}
        elif jenis[0] == "kunci":
            if not isinstance(l["kunci"], list) or not 1 <= len(l["kunci"]) <= 4:
                raise ValueError(f"langkah {i}: kunci = daftar 1–4 tombol, mis. ['Ctrl','s']")
            b["kunci"] = [str(k)[:20] for k in l["kunci"]]
        else:
            b["ketik"] = str(l["ketik"])[:2000]
        bersih.append(b)
    bukti = a.get("bukti") or {}
    if bukti and not str(bukti.get("berkas", "")).strip():
        raise ValueError("bukti: {berkas: 'jalur relatif folder kerja, boleh {k}'}")
    return {"nama": nama, "proses": proses, "langkah": bersih,
            "bukti": {"berkas": str(bukti["berkas"]), "min_byte": int(bukti.get("min_byte", 1))} if bukti else None,
            "disimpan": time.strftime("%Y-%m-%d %H:%M:%S")}


def isi_k(s, k, akar):
    # Path() menormalkan garis miring: dialog simpan Windows menolak jalur campur "C:/a\b" (uji 22 Des).
    return s.replace("{k}", str(k)).replace("{folder_kerja}", str(Path(akar)))


def jalur_aman(akar, rel):
    p = (Path(akar) / rel).resolve()
    if Path(akar).resolve() not in p.parents and p != Path(akar).resolve():
        raise ValueError("jalur di luar folder kerja")
    return p


# ── Pelari latar ───────────────────────────────────────────────────────────────────────────────────────
def pelari(berkas):
    job = json.loads(Path(berkas).read_text(encoding="utf-8"))
    akar = job["folder_kerja"]
    pr = job["prosedur"]
    simpan = lambda: Path(berkas).write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")  # noqa: E731
    henti = Path(berkas).with_suffix(".henti")
    job.update(status="berjalan", pid=os.getpid(), berhasil=0, gagal=0, catatan=[], jeda=[])
    simpan()

    def catat(s):
        job["catatan"] = (job["catatan"] + [time.strftime("%H:%M:%S ") + s])[-30:]
        job["diperbarui"] = time.strftime("%Y-%m-%d %H:%M:%S")
        simpan()

    if not pastikan_daemon():
        job["status"] = "gagal"
        catat("daemon DeskDive tak bisa dinyalakan")
        return
    dd = DeskDive()

    def amati():
        mulai_jeda = None
        while True:
            if henti.exists():
                raise InterruptedError
            r = dd.alat("desktop_observe", {"roi": {"x": 0, "y": 0, "width": 200, "height": 40}})
            if "result" in r:
                if mulai_jeda:
                    job["jeda"].append(round(time.time() - mulai_jeda, 1))
                    job["status"] = "berjalan"
                    catat("lanjut")
                info = teks_hasil(r)
                return info.get("envelope"), (info.get("active_window") or {}).get("title", "")
            if not paused(r):
                raise RuntimeError(json.dumps(r.get("error"))[:200])
            if not mulai_jeda:
                mulai_jeda = time.time()
            s = status_sesi() or {}
            sebab = s.get("pause_cause")
            if s.get("state") == "paused" and sebab in ("physical_takeover", "external_input"):
                if job["status"] != "berjalan":
                    job["status"] = "berjalan"
                if idle_dtk() >= IDLE_DTK:
                    cli("session", "resume")
                    catat(f"PC diam {IDLE_DTK} dtk → lanjut otomatis (jeda karena PC tersentuh)")
            elif job["status"] != "menunggu_lanjutkan":
                job["status"] = "menunggu_lanjutkan"
                catat(f"berhenti ({s.get('state')}/{sebab or '-'}) — menunggu pemilik menekan Lanjutkan/Play")
            if time.time() - mulai_jeda > 1800:
                raise TimeoutError("berhenti > 30 menit")
            time.sleep(1)

    def cocok(judul, l):
        s = l["sidik"]
        return judul == s if l["sidik_cara"] == "sama" else judul.endswith(s) if l["sidik_cara"] == "akhiran" else s in judul

    def pulihkan(env, judul):
        """Jendela aktif salah. Jendela LAIN milik app yang sama (dialog/peringatan tertinggal) → Escape;
        app lain → pindahkan fokus lewat Windows (tanpa input)."""
        utama = jendela_proses(pr["proses"])
        fg = u32.GetForegroundWindow()
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        if not utama:
            return f"app '{pr['proses']}' tidak terbuka — buka app-nya dulu"
        if fg and fg != utama and pid.value in _pid_proses(pr["proses"]):
            dd.alat("desktop_act", {"action": {"key": {"chord": ["Escape"]}}, "envelope": env})
            catat(f"jendela '{judul[:40]}' milik {pr['proses']} menghalangi → Escape")
        else:
            fokus_jendela(utama)
        return None

    def langkah_satu(l, k, pertama):
        for coba in range(4):
            for i in range(25):
                env, judul = amati()
                # langkah pertama putaran: jendela UTAMA app harus aktif — dialog sisa putaran gagal ditutup dulu
                if cocok(judul, l) and not (pertama and jendela_proses(pr["proses"]) != u32.GetForegroundWindow()):
                    break
                if i % 3 == 2:
                    tak_bisa = pulihkan(env, judul)
                    if tak_bisa:
                        raise RuntimeError(tak_bisa)   # app tertutup: percuma mengulang putaran
                time.sleep(0.3)
            else:
                return f"sidik ✗ (jendela aktif: {judul[:60]})"
            if "klik_jendela" in l:
                h = jendela_proses(pr["proses"])
                if not h:
                    return f"jendela {pr['proses']} tak ditemukan"
                aksi = {"click": {"target": {"point": titik_jendela(h, l["klik_jendela"]["x"], l["klik_jendela"]["y"])}, "button": "left", "count": 1}}
            elif "kunci" in l:
                aksi = {"key": {"chord": l["kunci"]}}
            else:
                aksi = {"text": isi_k(l["ketik"], k, akar)}
            r = dd.alat("desktop_act", {"action": aksi, "envelope": env})
            if "result" in r:
                time.sleep(l["jeda_ms"] / 1000)
                return None
            if not paused(r):
                return "aksi ditolak: " + json.dumps(r.get("error"))[:120]
        return "aksi terus ditolak (paused)"

    try:
        for k in range(job["mulai"], job["mulai"] + job["ulang"]):
            job["putaran"] = k
            simpan()
            ok = False
            for percobaan in range(1, 4):
                galat = None
                for n, l in enumerate(pr["langkah"], 1):
                    galat = langkah_satu(l, k, n == 1)
                    if galat:
                        galat = f"langkah {n}: {galat}"
                        break
                if not galat and pr.get("bukti"):
                    f = jalur_aman(akar, isi_k(pr["bukti"]["berkas"], k, akar))
                    uk = -1
                    for _ in range(240):
                        time.sleep(0.5)
                        if f.exists() and f.stat().st_size >= pr["bukti"]["min_byte"]:
                            if f.stat().st_size == uk:
                                break
                            uk = f.stat().st_size
                    if not (f.exists() and f.stat().st_size >= pr["bukti"]["min_byte"]):
                        galat = f"bukti berkas tak ada: {f.name}"
                if not galat:
                    ok = True
                    break
                catat(f"putaran {k} percobaan {percobaan} gagal — {galat}")
            job["berhasil" if ok else "gagal"] += 1
            catat(f"putaran {k}: {'✓' if ok else '✗'}")
        job["status"] = "selesai" if job["gagal"] == 0 else "gagal"
    except InterruptedError:
        job["status"] = "dihentikan"
    except Exception as e:  # noqa: BLE001
        job["status"] = "gagal"
        job["catatan"].append(f"galat: {str(e)[:200]}")
    finally:
        dd.tutup()
        catat(f"akhir: {job['status']} — berhasil {job['berhasil']}, gagal {job['gagal']}")


# ── Alat tambahan (MCP) ────────────────────────────────────────────────────────────────────────────────
ALAT_TAMBAHAN = [
    {"name": "fokus_app", "description": "Pindahkan fokus ke jendela sebuah app (nama program, mis. 'shotcut') tanpa klik/ketik. "
     "Pakai sebelum desktop_act bila jendela aktif salah.",
     "inputSchema": {"type": "object", "properties": {"proses": {"type": "string"}}, "required": ["proses"]}},
    {"name": "prosedur_simpan", "description": "Simpan prosedur TERBUKTI agar bisa diputar ulang TANPA AI. Rekam dulu dengan "
     "desktop_observe/desktop_act sampai berhasil, lalu tulis tiap langkah: sidik (teks di judul jendela aktif SEBELUM langkah), "
     "satu aksi: klik_jendela {x,y relatif jendela 0..1} | kunci ['Ctrl','a'] | ketik 'teks, {k}=nomor putaran'. "
     "bukti {berkas: jalur relatif folder kerja (boleh {k})} = tanda selesai yang dicek di disk.",
     "inputSchema": {"type": "object", "properties": {
         "nama": {"type": "string"}, "proses": {"type": "string"},
         "langkah": {"type": "array", "items": {"type": "object"}}, "bukti": {"type": "object"}},
         "required": ["nama", "proses", "langkah"]}},
    {"name": "prosedur_daftar", "description": "Daftar prosedur tersimpan.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "prosedur_putar", "description": "Putar prosedur tersimpan di LATAR tanpa AI, `ulang` kali. Kembali segera dgn status "
     "berjalan; pantau dgn prosedur_status. Bila PC tersentuh, berhenti lalu lanjut sendiri sesudah PC diam.",
     "inputSchema": {"type": "object", "properties": {"nama": {"type": "string"}, "ulang": {"type": "integer"},
                                                       "mulai": {"type": "integer"}}, "required": ["nama"]}},
    {"name": "prosedur_status", "description": "Status pekerjaan putar prosedur terakhir (atau `pekerjaan` tertentu).",
     "inputSchema": {"type": "object", "properties": {"pekerjaan": {"type": "string"}}}},
    {"name": "prosedur_hentikan", "description": "Hentikan pekerjaan putar prosedur yang sedang berjalan.",
     "inputSchema": {"type": "object", "properties": {"pekerjaan": {"type": "string"}}}},
]


def pekerjaan_terakhir(d, nama=None):
    if nama:
        f = d / "pekerjaan" / f"{nama}.json"
        return f if re.fullmatch(r"[a-z0-9_-]{1,60}", nama) and f.exists() else None
    semua = sorted((d / "pekerjaan").glob("*.json"), key=lambda p: p.stat().st_mtime)
    return semua[-1] if semua else None


def hasil(obj, galat=False):
    return {"content": [{"type": "text", "text": json.dumps(obj, ensure_ascii=False)}], "isError": galat}


def alat_tambahan(nama, a, akar):
    d = kerja_dir(akar)
    if nama == "fokus_app":
        h = jendela_proses(str(a.get("proses", "")))
        if not h:
            return hasil({"berhasil": False, "kesimpulan": f"jendela {a.get('proses')} tidak ditemukan — app belum dibuka?"}, True)
        ok, judul = fokus_jendela(h)
        return hasil({"berhasil": ok, "jendela_aktif": judul})
    if nama == "prosedur_simpan":
        p = validasi_prosedur(a)
        (d / "prosedur" / f"{p['nama']}.json").write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")
        return hasil({"berhasil": True, "nama": p["nama"], "langkah": len(p["langkah"])})
    if nama == "prosedur_daftar":
        daftar = []
        for f in sorted((d / "prosedur").glob("*.json")):
            p = json.loads(f.read_text(encoding="utf-8"))
            daftar.append({"nama": p["nama"], "proses": p["proses"], "langkah": len(p["langkah"]), "disimpan": p.get("disimpan")})
        return hasil({"prosedur": daftar})
    if nama == "prosedur_putar":
        f = d / "prosedur" / f"{a.get('nama', '')}.json"
        if not RE_NAMA.match(str(a.get("nama", ""))) or not f.exists():
            return hasil({"berhasil": False, "kesimpulan": "prosedur tidak ada — lihat prosedur_daftar"}, True)
        akhir = pekerjaan_terakhir(d)
        if akhir:
            j = json.loads(akhir.read_text(encoding="utf-8"))
            if j.get("status") in ("berjalan", "menunggu_lanjutkan", "antre"):
                return hasil({"berhasil": False, "kesimpulan": f"pekerjaan {akhir.stem} masih {j['status']} — tunggu/hentikan dulu"}, True)
        jid = time.strftime("%Y%m%d-%H%M%S")
        job = {"id": jid, "status": "antre", "prosedur": json.loads(f.read_text(encoding="utf-8")), "folder_kerja": str(akar),
               "ulang": max(1, min(int(a.get("ulang", 1)), MAKS_ULANG)), "mulai": max(1, int(a.get("mulai", 1)))}
        bj = d / "pekerjaan" / f"{jid}.json"
        bj.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--pelari", str(bj)], cwd=str(FOLDER_APP),
                         creationflags=TANPA_JENDELA | DETACHED, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True)
        return hasil({"status": "berjalan", "pekerjaan": jid, "ulang": job["ulang"],
                      "pantau": {"alat": "lokal_mcp_panggil", "argumen": {"id": "kendali-desktop", "alat": "prosedur_status"}}})
    if nama in ("prosedur_status", "prosedur_hentikan"):
        f = pekerjaan_terakhir(d, a.get("pekerjaan"))
        if not f:
            return hasil({"berhasil": False, "kesimpulan": "belum ada pekerjaan"}, True)
        if nama == "prosedur_hentikan":
            f.with_suffix(".henti").write_text("1")
        j = json.loads(f.read_text(encoding="utf-8"))
        st = j.get("status")
        ring = {"pekerjaan": j["id"], "prosedur": j["prosedur"]["nama"], "status": st, "putaran": j.get("putaran"),
                "ulang": j["ulang"], "berhasil_putaran": j.get("berhasil", 0), "gagal_putaran": j.get("gagal", 0),
                "catatan": j.get("catatan", [])[-5:]}
        if st == "menunggu_lanjutkan":
            ring.update(berhasil=False, kesimpulan="Terhenti: pemilik menekan Pause/Stop. Menunggu pemilik menekan Lanjutkan.")
        elif st in ("gagal", "dihentikan"):
            galat = next((c for c in reversed(j.get("catatan", [])) if ("galat" in c or "gagal —" in c) and "akhir:" not in c), "")
            ring.update(berhasil=False, kesimpulan=f"Pekerjaan {st}: {j.get('berhasil', 0)} berhasil, {j.get('gagal', 0)} gagal."
                        + (f" Penyebab: {galat}" if galat else ""))
        elif st == "selesai":
            ring.update(berhasil=True)
        else:
            ring["pantau"] = {"alat": "lokal_mcp_panggil", "argumen": {"id": "kendali-desktop", "alat": "prosedur_status"}}
        return hasil(ring)
    raise KeyError(nama)


# ── Server MCP stdio ───────────────────────────────────────────────────────────────────────────────────
def server(akar):
    kerja_dir(akar)
    dd = None
    tulis_lock = threading.Lock()

    def kirim(obj):
        with tulis_lock:
            sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
            sys.stdout.flush()

    def klien():
        nonlocal dd
        if dd is None:
            if not pastikan_daemon():
                raise RuntimeError("daemon DeskDive tak bisa dinyalakan")
            dd = DeskDive()
        return dd

    for baris in sys.stdin:
        try:
            m = json.loads(baris)
        except ValueError:
            continue
        mid, metode, p = m.get("id"), m.get("method"), m.get("params") or {}
        if mid is None:
            continue
        try:
            if metode == "initialize":
                kirim({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": p.get("protocolVersion", "2025-06-18"),
                       "capabilities": {"tools": {}}, "serverInfo": {"name": "kendali-desktop-adalocal", "version": "1.0.0"}}})
            elif metode == "tools/list":
                asli = klien().minta("tools/list").get("result", {}).get("tools", [])
                alat = [t for t in asli if t.get("name") not in ALAT_DISEMBUNYIKAN] + ALAT_TAMBAHAN
                kirim({"jsonrpc": "2.0", "id": mid, "result": {"tools": alat}})
            elif metode == "tools/call":
                nama, a = p.get("name", ""), p.get("arguments") or {}
                if nama in ALAT_DISEMBUNYIKAN:
                    raise PermissionError("resume hanya oleh pemilik PC (tombol Lanjutkan/Play), bukan oleh model")
                if any(t["name"] == nama for t in ALAT_TAMBAHAN):
                    kirim({"jsonrpc": "2.0", "id": mid, "result": alat_tambahan(nama, a, akar)})
                else:
                    # Uji adaGENTIC 22 Des: model menulis max_size: 1280 (satu angka) → DeskDive menolak. Ramah: n → [n, n].
                    if nama == "desktop_observe" and isinstance(a.get("max_size"), (int, float)):
                        a = {**a, "max_size": [int(a["max_size"]), int(a["max_size"])]}
                    r = klien().alat(nama, a)
                    if paused(r):
                        s = status_sesi() or {}
                        r = {"result": hasil({"berhasil": False, "status": "paused", "sebab": s.get("pause_cause"),
                             "kesimpulan": "DeskDive berhenti karena PC sedang dipakai/ditahan pemilik. Jangan ulangi terus; "
                                           "tunggu pemilik selesai atau minta pemilik menekan Lanjutkan."}, True)}
                    kirim({"jsonrpc": "2.0", "id": mid, **({"result": r["result"]} if "result" in r else {"error": r["error"]})})
            else:
                kirim({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "metode tak dikenal"}})
        except Exception as e:  # noqa: BLE001
            kirim({"jsonrpc": "2.0", "id": mid, "result": hasil({"berhasil": False, "kesimpulan": str(e)[:300]}, True)})
    if dd:
        dd.tutup()


def periksa():
    if not EXE.exists():
        print("deskdive.exe tidak ada")
        return 1
    v = subprocess.run([str(EXE), "--version"], capture_output=True, text=True, creationflags=TANPA_JENDELA, env=ENV_DD).stdout.strip()
    print(v)
    if not pastikan_daemon():
        print("daemon tak bisa dinyalakan")
        return 1
    print("daemon OK")
    return 0


if __name__ == "__main__":
    # JSON-RPC = UTF-8. Bawaan Windows cp1252 gagal pada "—"/"✗" (uji 22 Des: 'charmap' codec can't encode).
    for _s in (sys.stdin, sys.stdout, sys.stderr):
        _s.reconfigure(encoding="utf-8")
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        sys.exit(periksa())
    if len(sys.argv) > 2 and sys.argv[1] == "--pelari":
        pelari(sys.argv[2])
        sys.exit(0)
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    server(sys.argv[1])
