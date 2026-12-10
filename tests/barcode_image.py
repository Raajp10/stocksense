"""Draw a real EAN-13 barcode (GS1 encoding) for scanner tests."""
from PIL import Image, ImageDraw

L = ['0001101', '0011001', '0010011', '0111101', '0100011', '0110001', '0101111', '0111011', '0110111', '0001011']
G = ['0100111', '0110011', '0011011', '0100001', '0011101', '0111001', '0000101', '0010001', '0001001', '0010111']
R = ['1110010', '1100110', '1101100', '1000010', '1011100', '1001110', '1010000', '1000100', '1001000', '1110100']
PARITY = ['LLLLLL', 'LLGLGG', 'LLGGLG', 'LLGGGL', 'LGLLGG', 'LGGLLG', 'LGGGLL', 'LGLGLG', 'LGLGGL', 'LGGLGL']


def ean13_bits(code):
    """Encode an EAN-13 value into barcode modules."""
    assert len(code) == 13 and code.isdigit()
    first, left, right = int(code[0]), code[1:7], code[7:]
    bits = '101'
    for digit, side in zip(left, PARITY[first]):
        bits += (L if side == 'L' else G)[int(digit)]
    bits += '01010'
    bits += ''.join(R[int(d)] for d in right)
    return bits + '101'


def ean13_image(code, module=4, height=180, quiet=12):
    """Draw a scannable EAN-13 image for the test."""
    bits = ean13_bits(code)
    image = Image.new('RGB', ((len(bits) + quiet * 2) * module, height + 40), 'white')
    draw = ImageDraw.Draw(image)
    for i, bit in enumerate(bits):
        if bit == '1':
            x = (quiet + i) * module
            draw.rectangle((x, 20, x + module - 1, 20 + height), fill='black')
    return image
