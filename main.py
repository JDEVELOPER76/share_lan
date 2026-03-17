import tkinter as tk
from tkinter import filedialog , messagebox
from tkinter import scrolledtext
import wlan
from server import IniciarServer
import sys 
import threading
from pathlib import Path

colores = ["black","white","green","red"]


def _ruta_recurso(nombre: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / nombre


class RedireccionLogEntry:
    def __init__(self, text_widget: tk.Text, max_lines: int = 400):
        self.text_widget = text_widget
        self.max_lines = max_lines
        self.encoding = "utf-8"

    def write(self, text: str):
        if not text:
            return 0

        self.text_widget.after(0, self._actualizar_texto, text.replace("\r", ""))
        return len(text)

    def flush(self):
        return None

    def isatty(self):
        return False

    def writable(self):
        return True

    def writelines(self, lines):
        self.write("".join(lines))

    def _actualizar_texto(self, texto: str):
        self.text_widget.configure(state="normal")
        self.text_widget.insert(tk.END, texto)

        total_lineas = int(self.text_widget.index("end-1c").split(".")[0])
        if total_lineas > self.max_lines:
            lineas_extra = total_lineas - self.max_lines
            self.text_widget.delete("1.0", f"{lineas_extra + 1}.0")

        self.text_widget.see(tk.END)
        self.text_widget.configure(state="disabled")

class Ventana(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Server local")
        self._configurar_icono()
        self.state("zoomed")
        self.mini_frame = tk.Frame(self,bg=colores[0],width=300,height=50,)
        self.mini_frame.place(x=10,y=10)
        self.alerta = tk.Label(self.mini_frame, text="Esperando conexión...",font=("arial",12),bg=colores[0],fg=colores[1])
        self.alerta.pack(pady=10)
        self.config(bg=colores[0])
        self.presentacion = tk.Label(self, text="Server lan para distribuir archivos",font=("arial",15),bg=colores[0],fg=colores[1])
        self.presentacion.pack(pady=20)
        self.columna = tk.Frame(self,bg=colores[1],width=600,height=130,background=colores[0])
        self.columna.pack(pady=20)
        self.puerto_label = tk.Label(self.columna, text="Puerto:",font=("arial",12),bg=colores[0],fg=colores[1])
        self.puerto_label.place(x=10,y=10)
        self.puerto_entrada = tk.Entry(self.columna,font=("arial",12),bg=colores[1],fg=colores[0])
        self.puerto_entrada.insert(0,"8000")
        self.puerto_entrada.place(x=10,y=40)
        self.seleccion_carpeta_label = tk.Label(self.columna, text="Seleccionar carpeta:",font=("arial",12),bg=colores[0],fg=colores[1])
        self.seleccion_carpeta_label.place(x=400,y=10)
        self.seleccion_carpeta_boton = tk.Button(self.columna, text="Examinar",command=self.escoger_carpeta,font=("arial",12),bg=colores[1],fg=colores[0])
        self.seleccion_carpeta_boton.place(x=435,y=40)
        self.iniciar_button = tk.Button(self, text="Iniciar Server",font=("arial",12),bg=colores[1],fg=colores[0],command=self.gestionar_server)
        self.iniciar_button.pack(pady=20)
        self.log_label = tk.Label(self, text="Logs CMD:", font=("arial",12), bg=colores[0], fg=colores[1])
        self.log_label.pack(pady=(5, 5))
        self.entrada_logs = scrolledtext.ScrolledText(
            self,
            width=120,
            height=18,
            bg=colores[0],
            fg=colores[1],
            insertbackground=colores[1],
            wrap="word",
            state="disabled"
        )
        self.entrada_logs.pack(pady=(0, 20), fill="both", padx=20, expand=True)

        self.stdout_original = sys.stdout
        self.stderr_original = sys.stderr
        self.obtener_logs_cmd()
        self.protocol("WM_DELETE_WINDOW", self.cerrar_app)

        self.carpeta = None
        self.servidor = None
        self.deteniendo_servidor = False
        self.boton_bg_normal = colores[1]
        self.boton_fg_normal = colores[0]

    def _configurar_icono(self):
        ruta_icono = _ruta_recurso("_icono.png")
        if not ruta_icono.exists():
            return

        try:
            self._icono_img = tk.PhotoImage(file=str(ruta_icono))
            self.iconphoto(True, self._icono_img)
        except tk.TclError:
            pass
        
        
    def conexion_frame(self):
        if self.carpeta:
            self.alerta.config(text=f"{self.carpeta}",font=("arial",10),bg=colores[2])
    
    def correr_server(self):
        if self.deteniendo_servidor:
            return

        if self.servidor and self.servidor.esta_activo():
            messagebox.showinfo("Servidor activo", "El servidor ya esta en ejecucion.")
            return

        if self.carpeta:
            puerto = self.puerto_entrada.get()
            if puerto.isdigit():
                puerto = int(puerto)
                self.servidor = IniciarServer(self.carpeta,puerto)
                iniciado = self.servidor.iniciar()
                if iniciado:
                    self.alerta.config(text=f"Servidor iniciado en http://{wlan.ObtenerIP.obtener_ip()}:{puerto}",font=("arial",10),bg=colores[3])
                    self._estado_boton_activo()
            else:
                messagebox.showerror("Error de puerto", "El puerto debe ser un número entero.")
        else:
            messagebox.showwarning("Carpeta no seleccionada", "Por favor, selecciona una carpeta antes de iniciar el servidor.")

    def gestionar_server(self):
        if self.servidor and self.servidor.esta_activo():
            self.para_servidor()
        else:
            self.correr_server()
    
    def obtener_logs_cmd(self):
        redireccionador = RedireccionLogEntry(self.entrada_logs)
        sys.stdout = redireccionador
        sys.stderr = redireccionador

    def cerrar_app(self):
        self.para_servidor(notificar=False, usar_hilo=False)
        sys.stdout = self.stdout_original
        sys.stderr = self.stderr_original
        self.destroy()
    
    def escoger_carpeta(self):
        self.carpeta = filedialog.askdirectory()
        if self.carpeta:
            self.conexion_frame()
            messagebox.showinfo("Carpeta seleccionada", f"Has seleccionado la carpeta: {self.carpeta}")
        else:
            messagebox.showwarning("No se seleccionó carpeta", "No has seleccionado ninguna carpeta.")
    
    def para_servidor(self, notificar: bool = True, usar_hilo: bool = True):
        if not self.servidor:
            if notificar:
                messagebox.showinfo("Servidor", "No hay servidor en ejecucion.")
            self._estado_boton_inactivo()
            return

        if usar_hilo:
            if self.deteniendo_servidor:
                return

            self.deteniendo_servidor = True
            self._estado_boton_parando()
            threading.Thread(target=self._parar_servidor_worker, args=(notificar,), daemon=True).start()
            return

        detenido = self.servidor.parar()
        self._post_parada_servidor(detenido, notificar)

    def _parar_servidor_worker(self, notificar: bool):
        detenido = self.servidor.parar() if self.servidor else True
        self.after(0, self._post_parada_servidor, detenido, notificar)

    def _post_parada_servidor(self, detenido: bool, notificar: bool):
        self.deteniendo_servidor = False

        if detenido:
            self.alerta.config(text="Servidor detenido",font=("arial",12),bg=colores[0])
            self.servidor = None
            self._estado_boton_inactivo()
        elif notificar:
            messagebox.showwarning("Servidor", "No se pudo detener el servidor correctamente.")
            if self.servidor and self.servidor.esta_activo():
                self._estado_boton_activo()
            else:
                self._estado_boton_inactivo()

    def _estado_boton_activo(self):
        self.iniciar_button.config(text="Parar", bg=colores[3], fg=colores[1], state="normal")

    def _estado_boton_parando(self):
        self.iniciar_button.config(text="Parando...", bg=colores[3], fg=colores[1], state="disabled")

    def _estado_boton_inactivo(self):
        self.iniciar_button.config(text="Iniciar Server", bg=self.boton_bg_normal, fg=self.boton_fg_normal, state="normal")
    
    def loop(self):
        self.mainloop()
    
        
if __name__ == "__main__":
    ventana = Ventana()
    
    ventana.loop()