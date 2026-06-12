import fastapi
import uvicorn
import threading
import wlan
import io
import zipfile
import json
import sys
import os
from pathlib import Path
from datetime import datetime
from fastapi import HTTPException, Query, File, Form, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from urllib.parse import quote

app = fastapi.FastAPI(
    title="Servidor LAN de Archivos",
    version="3.1.0",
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
    
    # Si la ruta está vacía, devolver la carpeta base
    if not ruta_limpia:
        return base
    
    destino = (base / ruta_limpia).resolve()

    # Verificar que no se salga de la carpeta base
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
        "version": "3.1.0",
        "endpoints": [
            "/api/estado",
            "/api/contenido",
            "/api/contenido/{ruta:path}",
            "/descargar/{archivo_ruta:path}",
            "/descargar-carpeta/{carpeta_ruta:path}",
            "/subir/{carpeta_ruta:path}"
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
    if compartida:
        base_path = Path(BASE_FOLDER)
        return {
            "ok": True,
            "carpeta_configurada": compartida,
            "carpeta": BASE_FOLDER,
            "carpeta_nombre": base_path.name,
            "carpeta_padre": str(base_path.parent) if base_path.parent != base_path else None
        }
    return {
        "ok": True,
        "carpeta_configurada": compartida,
        "carpeta": None
    }


@app.get("/api/carpetas")
def ver_carpetas():
    """Endpoint legacy - muestra solo carpetas"""
    base = _obtener_base_folder()
    carpetas = []
    
    # Mostrar solo carpetas de la raíz
    for item in sorted(base.iterdir(), key=lambda x: x.name.lower()):
        if item.is_dir():
            carpetas.append({
                "nombre": item.name,
                "ruta": item.relative_to(base).as_posix(),
                "cantidad_archivos": sum(1 for f in item.rglob("*") if f.is_file())
            })
    
    # También incluir archivos de la raíz en una sección separada
    archivos_root = []
    for item in sorted(base.iterdir(), key=lambda x: x.name.lower()):
        if item.is_file():
            stat = item.stat()
            archivos_root.append({
                "nombre": item.name,
                "ruta": item.relative_to(base).as_posix(),
                "tamano_bytes": stat.st_size,
                "modificado": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")
            })

    return {
        "base_folder": str(base),
        "total_carpetas": len(carpetas),
        "carpetas": carpetas,
        "archivos_raiz": archivos_root,
        "total_archivos_raiz": len(archivos_root)
    }


@app.get("/api/contenido")
def obtener_contenido_raiz():
    """Obtener todo el contenido de la raíz (archivos y carpetas)"""
    return obtener_contenido("")


@app.get("/api/contenido/{ruta:path}")
def obtener_contenido(ruta: str = ""):
    """Obtener archivos y carpetas de una ruta específica"""
    base = _obtener_base_folder()
    carpeta = _resolver_carpeta(ruta)
    
    archivos = []
    carpetas = []
    
    # Listar todo el contenido de la carpeta actual
    for item in sorted(carpeta.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if item.is_dir():
            # Es una carpeta
            cantidad_archivos = sum(1 for f in item.rglob("*") if f.is_file())
            carpetas.append({
                "tipo": "carpeta",
                "nombre": item.name,
                "ruta_relativa": item.relative_to(base).as_posix(),
                "cantidad_archivos": cantidad_archivos,
                "download_url": f"/descargar-carpeta/{item.relative_to(base).as_posix()}"
            })
        else:
            # Es un archivo
            stat = item.stat()
            archivos.append({
                "tipo": "archivo",
                "nombre": item.name,
                "ruta_relativa": item.relative_to(base).as_posix(),
                "tamano_bytes": stat.st_size,
                "tamano_legible": _formatear_tamano(stat.st_size),
                "modificado": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                "download_url": f"/descargar/{item.relative_to(base).as_posix()}"
            })
    
    # Información de navegación (breadcrumb)
    breadcrumb = _generar_breadcrumb(ruta, base)
    
    return {
        "ruta_actual": ruta if ruta else "raiz",
        "nombre_carpeta": carpeta.name if ruta else base.name,
        "ruta_completa": str(carpeta),
        "breadcrumb": breadcrumb,
        "total_carpetas": len(carpetas),
        "carpetas": carpetas,
        "total_archivos": len(archivos),
        "archivos": archivos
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
    """Endpoint específico para obtener solo archivos (sin carpetas)"""
    base = _obtener_base_folder()
    carpeta = _resolver_carpeta(carpeta_ruta)
    archivos = []
    
    # Determinar qué archivos listar
    if recursivo:
        archivos_encontrados = [item for item in carpeta.rglob("*") if item.is_file()]
    else:
        archivos_encontrados = [item for item in carpeta.iterdir() if item.is_file()]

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
            "tamano_legible": _formatear_tamano(stat.st_size),
            "modificado": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            "download_url": f"/descargar/{quote(ruta_global, safe='/')}"
        })

    return {
        "carpeta": carpeta.name if carpeta_ruta else base.name,
        "ruta": carpeta_ruta,
        "ruta_completa": str(carpeta),
        "filtro": q,
        "recursivo": recursivo,
        "total": len(archivos),
        "archivos": archivos
    }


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
    # Usar el nombre real de la carpeta para el ZIP
    nombre_zip = f"{carpeta.name}.zip"

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zip_file:
        for item in carpeta.rglob("*"):
            if item.is_file():
                # Mantener la estructura relativa a la carpeta que se está descargando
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
            "tamano_bytes": destino.stat().st_size,
            "tamano_legible": _formatear_tamano(destino.stat().st_size)
        })

    return {
        "ok": True,
        "carpeta": carpeta_destino.name if carpeta_ruta else base.name,
        "total": len(guardados),
        "archivos": guardados
    }


# Funciones auxiliares
def _formatear_tamano(tamano_bytes: int) -> str:
    """Formatea el tamaño de bytes a una representación legible"""
    for unidad in ['B', 'KB', 'MB', 'GB', 'TB']:
        if tamano_bytes < 1024.0:
            return f"{tamano_bytes:.1f} {unidad}" if unidad != 'B' else f"{tamano_bytes} {unidad}"
        tamano_bytes /= 1024.0
    return f"{tamano_bytes:.1f} PB"


def _generar_breadcrumb(ruta_actual: str, base: Path) -> list:
    """Genera breadcrumb para navegación"""
    breadcrumb = [{"nombre": base.name, "ruta": ""}]
    
    if ruta_actual:
        partes = Path(ruta_actual).parts
        ruta_acumulada = ""
        for parte in partes:
            ruta_acumulada = str(Path(ruta_acumulada) / parte) if ruta_acumulada else parte
            breadcrumb.append({
                "nombre": parte,
                "ruta": ruta_acumulada
            })
    
    return breadcrumb


# Endpoints legacy para compatibilidad
@app.get("/carpetas")
def ver_carpetas_legacy():
    """Endpoint legacy - solo carpetas de raíz"""
    base = _obtener_base_folder()
    carpetas = [item.name for item in sorted(base.iterdir(), key=lambda x: x.name.lower()) if item.is_dir()]
    return {"carpetas": carpetas}


@app.get("/archivos/{carpeta_name}")
def obtener_archivos_legacy(carpeta_name: str):
    """Endpoint legacy - solo archivos de una carpeta"""
    data = obtener_archivos(carpeta_name, q="", recursivo=False)
    return {
        "carpeta": carpeta_name,
        "archivos": [item["nombre"] for item in data["archivos"]]
    }


class IniciarServer:
    def __init__(self, carpeta, puerto):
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

        # Validar que la carpeta existe
        if not os.path.exists(self.carpeta):
            print(f"ERROR:    La carpeta '{self.carpeta}' no existe")
            return False
            
        if not os.path.isdir(self.carpeta):
            print(f"ERROR:    '{self.carpeta}' no es una carpeta")
            return False

        self.obtener_carpeta()
        config = uvicorn.Config(app, host="0.0.0.0", port=self.puerto, log_level="info")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        
        # Mostrar información de la carpeta compartida
        carpeta_nombre = Path(self.carpeta).name
        print(f"INFO:     Carpeta compartida: {self.carpeta}")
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