"""Gera o ícone do Got It! ocupando o quadro como o do Prumo PDF.
Uso (na raiz do repositório): python build/gerar_icone.py assets/icon-1024.png assets"""
import sys
from PIL import Image, ImageDraw, ImageFilter

src, out = sys.argv[1], sys.argv[2]
art = Image.open(src).convert("RGB")
CROP = 40                      # tira a moldura clara da arte e aproxima o post-it
art = art.crop((CROP, CROP, 1024 - CROP, 1024 - CROP))

M = 4096                       # mestre em alta resolução para bordas lisas
MARGIN = M // 32               # mesma margem do Prumo (8 px em 256)
RADIUS = int(M * 0.18)         # mesmo raio de canto do Prumo (~46 px em 256)
tile = M - 2 * MARGIN
mask = Image.new("L", (M, M), 0)
ImageDraw.Draw(mask).rounded_rectangle((MARGIN, MARGIN, M - MARGIN - 1, M - MARGIN - 1), RADIUS, fill=255)
master = Image.new("RGBA", (M, M), (0, 0, 0, 0))
master.paste(art.resize((tile, tile), Image.LANCZOS), (MARGIN, MARGIN))
master.putalpha(mask)

def at(size):
    im = master.resize((size, size), Image.LANCZOS)
    if size <= 32:
        im = im.filter(ImageFilter.UnsharpMask(radius=0.6, percent=60, threshold=0))
    return im

sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
frames = [at(s) for s in sizes]
frames[-1].save(f"{out}/GotIt.ico", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
at(256).save(f"{out}/icon-256.png")
at(1024).save(f"{out}/icon-rounded-1024.png")


