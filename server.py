import fastapi
import uvicorn
import threading
import wlan
import io
import zipfile
import json
import sys
from pathlib import Path
from datetime import datetime
from fastapi import HTTPException, Query, File, Form, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from urllib.parse import quote

app = fastapi.FastAPI(
    title="Servidor LAN de Archivos",
    version="2.1.0",
    description="API para listar y descargar archivos compartidos en red local."
)

BASE_FOLDER = ""
BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
INDEX_HTML = BASE_DIR / "templates" / "index.html"


def _obtener_base_folder() -> Path:
    if not BASE_FOLDER:
        raise HTTPException(status_code=503, detail="Servidor sin carpeta configurada")

    ruta = Path(BASE_FOLDER).resolve()
    if not ruta.exists() or not ruta.is_dir():
        raise HTTPException(status_code=503, detail="La carpeta compartida no existe")

    return ruta


def _resolver_ruta(ruta_relativa: str = "") -> Path:
    base = _obtener_base_folder()
    ruta_limpia = (ruta_relativa or "").strip().replace("\\", "/")
    destino = (base / ruta_limpia).resolve()

    if base != destino and base not in destino.parents:
        raise HTTPException(status_code=400, detail="Ruta invalida")

    return destino


def _resolver_carpeta(ruta_relativa: str = "") -> Path:
    destino = _resolver_ruta(ruta_relativa)

    if not destino.exists() or not destino.is_dir():
        raise HTTPException(status_code=404, detail="Carpeta no encontrada")

    return destino


def _resolver_archivo(ruta_relativa: str) -> Path:
    archivo = _resolver_ruta(ruta_relativa)

    if not archivo.exists() or not archivo.is_file():
        raise HTTPException(status_code=404, detail="Archivo no encontrado")

    return archivo


@app.get("/")
def main():
    if INDEX_HTML.exists():
        return FileResponse(INDEX_HTML)

    return {
        "message": "Interfaz no encontrada. Revisa templates/index.html"
    }


@app.get("/api")
def api_info():
    return {
        "nombre": "Servidor LAN de Archivos",
        "version": "2.1.0",
        "endpoints": [
            "/api/estado",
            "/api/carpetas",
            "/api/archivos/{carpeta_ruta}",
            "/descargar/{archivo_ruta}",
            "/descargar-carpeta/{carpeta_ruta}",
            "/subir/{carpeta_ruta}"
        ]
    }


async def _guardar_upload(destino: Path, archivo: UploadFile):
    destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("wb") as salida:
        while True:
            bloque = await archivo.read(1024 * 1024)
            if not bloque:
                break
            salida.write(bloque)


def _normalizar_ruta_subida(ruta: str) -> str:
    valor = (ruta or "").strip().replace("\\", "/")
    if not valor:
        raise HTTPException(status_code=400, detail="Ruta relativa vacia en subida")

    if valor.startswith("/"):
        raise HTTPException(status_code=400, detail="Ruta relativa invalida")

    if ".." in Path(valor).parts:
        raise HTTPException(status_code=400, detail="Ruta relativa invalida")

    return valor


@app.get("/api/estado")
def estado():
    compartida = bool(BASE_FOLDER)
    return {
        "ok": True,
        "carpeta_configurada": compartida,
        "carpeta": BASE_FOLDER if compartida else None
    }


@app.get("/api/carpetas")
def ver_carpetas():
    base = _obtener_base_folder()
    carpetas = []
    todas = [base]
    todas.extend(sorted((item for item in base.rglob("*") if item.is_dir()), key=lambda x: str(x.relative_to(base)).lower()))

    for item in todas:
        ruta_relativa = "" if item == base else item.relative_to(base).as_posix()
        cantidad_archivos = sum(1 for f in item.rglob("*") if f.is_file())
        profundidad = 0 if not ruta_relativa else ruta_relativa.count("/") + 1

        carpetas.append({
            "nombre": "." if not ruta_relativa else ruta_relativa,
            "ruta": ruta_relativa,
            "profundidad": profundidad,
            "cantidad_archivos": cantidad_archivos
        })

    return {
        "base_folder": str(base),
        "total": len(carpetas),
        "carpetas": carpetas
    }


@app.get("/api/archivos")
def obtener_archivos_root(
    q: str = Query(default="", description="Filtro por nombre"),
    recursivo: bool = Query(default=True, description="Incluye subcarpetas")
):
    return obtener_archivos("", q, recursivo)


@app.get("/api/archivos/{carpeta_ruta:path}")
def obtener_archivos(
    carpeta_ruta: str,
    q: str = Query(default="", description="Filtro por nombre"),
    recursivo: bool = Query(default=True, description="Incluye subcarpetas")
):
    base = _obtener_base_folder()
    carpeta = _resolver_carpeta(carpeta_ruta)
    archivos = []
    iterador = carpeta.rglob("*") if recursivo else carpeta.iterdir()
    archivos_encontrados = [item for item in iterador if item.is_file()]

    for item in sorted(archivos_encontrados, key=lambda x: str(x.relative_to(carpeta)).lower()):
        nombre_archivo = item.name
        if q and q.lower() not in nombre_archivo.lower():
            continue

        ruta_en_carpeta = item.relative_to(carpeta).as_posix()
        ruta_global = item.relative_to(base).as_posix()
        stat = item.stat()
        archivos.append({
            "nombre": nombre_archivo,
            "ruta_en_carpeta": ruta_en_carpeta,
            "ruta_relativa": ruta_global,
            "tamano_bytes": stat.st_size,
            "modificado": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            "download_url": f"/descargar/{quote(ruta_global, safe='/')}"
        })

    return {
        "carpeta": "." if not carpeta_ruta else carpeta_ruta,
        "ruta": carpeta_ruta,
        "filtro": q,
        "recursivo": recursivo,
        "total": len(archivos),
        "archivos": archivos
    }


@app.get("/descargar/{carpeta_name}/{archivo_name}")
def obtener_archivo_legacy(carpeta_name: str, archivo_name: str):
    ruta_relativa = f"{carpeta_name}/{archivo_name}" if carpeta_name else archivo_name
    return obtener_archivo(ruta_relativa)


@app.get("/descargar/{archivo_ruta:path}")
def obtener_archivo(archivo_ruta: str):
    archivo = _resolver_archivo(archivo_ruta)
    return FileResponse(str(archivo), filename=archivo.name)


@app.get("/descargar-carpeta")
def descargar_carpeta_root():
    return descargar_carpeta("")


@app.get("/descargar-carpeta/{carpeta_ruta:path}")
def descargar_carpeta(carpeta_ruta: str):
    carpeta = _resolver_carpeta(carpeta_ruta)
    nombre_zip = (carpeta.name or "compartido") + ".zip"

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zip_file:
        for item in carpeta.rglob("*"):
            if item.is_file():
                arcname = item.relative_to(carpeta).as_posix()
                zip_file.write(item, arcname=arcname)

    buffer.seek(0)
    headers = {"Content-Disposition": f'attachment; filename="{nombre_zip}"'}
    return StreamingResponse(buffer, media_type="application/zip", headers=headers)


@app.post("/subir")
async def subir_archivos_root(
    archivos: list[UploadFile] = File(...),
    rutas_relativas: str = Form(default="")
):
    return await subir_archivos("", archivos, rutas_relativas)


@app.post("/subir/{carpeta_ruta:path}")
async def subir_archivos(
    carpeta_ruta: str,
    archivos: list[UploadFile] = File(...),
    rutas_relativas: str = Form(default="")
):
    base = _obtener_base_folder()
    carpeta_destino = _resolver_carpeta(carpeta_ruta)

    rutas = []
    if rutas_relativas:
        try:
            rutas = json.loads(rutas_relativas)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="rutas_relativas debe ser JSON valido") from exc

        if not isinstance(rutas, list):
            raise HTTPException(status_code=400, detail="rutas_relativas debe ser una lista")

        if len(rutas) != len(archivos):
            raise HTTPException(status_code=400, detail="rutas_relativas debe tener el mismo tamano que archivos")

    guardados = []
    for indice, archivo in enumerate(archivos):
        if rutas:
            ruta_archivo = _normalizar_ruta_subida(str(rutas[indice]))
            destino_relativo = f"{carpeta_ruta}/{ruta_archivo}" if carpeta_ruta else ruta_archivo
        else:
            nombre = _normalizar_ruta_subida((archivo.filename or f"archivo_{indice + 1}").strip())
            destino_relativo = f"{carpeta_ruta}/{nombre}" if carpeta_ruta else nombre

        destino = _resolver_ruta(destino_relativo)
        await _guardar_upload(destino, archivo)
        await archivo.close()

        guardados.append({
            "nombre": destino.name,
            "ruta_relativa": destino.relative_to(base).as_posix(),
            "tamano_bytes": destino.stat().st_size
        })

    return {
        "ok": True,
        "carpeta": "." if not carpeta_ruta else carpeta_ruta,
        "total": len(guardados),
        "archivos": guardados
    }


@app.get("/carpetas")
def ver_carpetas_legacy():
    base = _obtener_base_folder()
    carpetas = [item.name for item in sorted(base.iterdir(), key=lambda x: x.name.lower()) if item.is_dir()]
    return {"carpetas": carpetas}


@app.get("/archivos/{carpeta_name}")
def obtener_archivos_legacy(carpeta_name: str):
    data = obtener_archivos(carpeta_name, q="", recursivo=False)
    return {
        "carpeta": carpeta_name,
        "archivos": [item["nombre"] for item in data["archivos"]]
    }


class IniciarServer:
    def __init__(self,carpeta,puerto):
        self.carpeta = carpeta
        self.puerto = puerto
        self.server = None
        self.thread = None
        
    def obtener_carpeta(self):
        global BASE_FOLDER
        BASE_FOLDER = self.carpeta
    
    def iniciar(self):
        if self.thread and self.thread.is_alive():
            print("INFO:     El servidor ya esta en ejecucion")
            return False

        self.obtener_carpeta()
        config = uvicorn.Config(app, host="0.0.0.0", port=self.puerto, log_level="info")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        print(f"INFO:     Servidor iniciado en http://{wlan.ObtenerIP.obtener_ip()}:{self.puerto}")
        return True

    def parar(self, timeout: float = 5.0):
        global BASE_FOLDER

        if not self.thread or not self.server:
            print("INFO:     No hay servidor en ejecucion")
            return True

        if not self.thread.is_alive():
            self.server = None
            self.thread = None
            BASE_FOLDER = ""
            print("INFO:     Servidor ya estaba detenido")
            return True

        self.server.should_exit = True
        self.thread.join(timeout=timeout)

        if self.thread.is_alive():
            # Fallback forzado si Uvicorn no sale con should_exit a tiempo.
            self.server.force_exit = True
            self.thread.join(timeout=2.0)

        detenido = not self.thread.is_alive()

        if detenido:
            print("INFO:     Servidor detenido correctamente")
            self.server = None
            self.thread = None
        else:
            print("WARN:     No se pudo detener el servidor dentro del tiempo esperado")

        BASE_FOLDER = ""

        return detenido

    def esta_activo(self):
        return bool(self.thread and self.thread.is_alive())

