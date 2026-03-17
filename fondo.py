from PIL import Image

# abrir png con transparencia
img = Image.open("icono.png").convert("RGBA")

# crear fondo
fondo = Image.new("RGBA", img.size, (255,255,255,255))  # blanco

# pegar imagen encima
fondo.paste(img, (0, 0), img)

# guardar
fondo.save("_icono.png")


