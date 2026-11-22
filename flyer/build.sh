#!/bin/sh
# Build flyer/unobox_flyer.pdf from unobox_flyer.html (prepares images, prints with headless Chrome).
set -e
cd "$(dirname "$0")"
mkdir -p assets
python3 - <<'PY'
from PIL import Image, ImageDraw, ImageFilter, ImageChops

def cutout(src, box, out):
    """Drop the render's flat grey background so the case can sit on a dark page."""
    im = Image.open(src).convert('RGB')
    key = (255, 0, 255)
    for seed in [(0, 0), (im.width - 1, 0), (0, im.height - 1), (im.width - 1, im.height - 1)]:
        ImageDraw.floodfill(im, seed, key, thresh=40)
    mask = Image.new('L', im.size, 255)
    mask.putdata([0 if p == key else 255 for p in im.getdata()])
    mask = mask.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(0.8))
    rgba = Image.open(src).convert('RGBA')
    rgba.putalpha(mask)
    rgba.crop(box).save(out)

cutout('../case/uno_case_assembly.png', (270, 150, 1330, 1120), 'assets/hero.png')
Image.open('../case/uno_case_dimensions.png').crop((250, 300, 1350, 1060)).save('assets/size.png')

logo = Image.open('unomove_logo.png').convert('RGBA')
logo.crop((474, 0, 1237, 839)).save('assets/logo_mark.png')

# Headline as an image: Chrome's PDF output draws gradient-filled CJK text as a solid block.
from PIL import ImageFont
font = ImageFont.truetype('/System/Library/Fonts/Hiragino Sans GB.ttc', 300, index=2)
white, grad_part = '看见 · 思考 · ', '驾驶'
w1, w2 = font.getlength(white), font.getlength(grad_part)
W, H = int(w1 + w2) + 40, 400
head = Image.new('RGBA', (W, H), (0, 0, 0, 0))
ImageDraw.Draw(head).text((20, 40), white, font=font, fill='white')
m = Image.new('L', (W, H), 0)
ImageDraw.Draw(m).text((20 + w1, 40), grad_part, font=font, fill=255)
stops = [(250, 198, 112), (232, 143, 176), (164, 180, 232)]
ramp = Image.new('RGB', (W, 1))
for x in range(W):
    t = min(max((x - 20 - w1) / w2, 0), 1) * 2
    a, b2 = stops[min(int(t), 1)], stops[min(int(t), 1) + 1]
    f = t - min(int(t), 1)
    ramp.putpixel((x, 0), tuple(round(a[i] + (b2[i] - a[i]) * f) for i in range(3)))
head.paste(ramp.resize((W, H)), (0, 0), m)
head.crop(head.getbbox()).save('assets/headline.png')
PY
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless --disable-gpu \
  --no-pdf-header-footer --print-to-pdf=unobox_flyer.pdf "file://$PWD/unobox_flyer.html" 2>/dev/null
echo "wrote $PWD/unobox_flyer.pdf"
