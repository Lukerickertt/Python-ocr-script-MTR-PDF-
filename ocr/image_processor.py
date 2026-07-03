"""
Pré-processamento de imagens para maximizar a qualidade do OCR.

Pipeline aplicado (nesta ordem):
    1. Conversão para escala de cinza
    2. Redução de ruído
    3. Aumento de contraste (CLAHE)
    4. Correção de inclinação (deskew)
    5. Binarização (threshold adaptativo)
    6. Redimensionamento (upscale quando a imagem é pequena)
"""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from .utils import OCRError

# Se a menor dimensão da imagem for menor que este valor (em pixels),
# fazemos upscale para melhorar o reconhecimento de caracteres pequenos.
MIN_DIMENSION_FOR_OCR = 1500

# Ângulo máximo (em graus) considerado como inclinação corrigível.
# Acima disso, assumimos erro de detecção e não corrigimos, para evitar
# girar a imagem de forma equivocada.
MAX_DESKEW_ANGLE = 15.0


def pil_to_cv2(image: Image.Image) -> np.ndarray:
    """Converte uma imagem PIL (RGB) para um array OpenCV (BGR)."""
    rgb_array = np.array(image.convert("RGB"))
    return cv2.cvtColor(rgb_array, cv2.COLOR_RGB2BGR)


def cv2_to_pil(image: np.ndarray) -> Image.Image:
    """Converte um array OpenCV de volta para imagem PIL (RGB)."""
    if len(image.shape) == 2:
        return Image.fromarray(image)
    rgb_array = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    return Image.fromarray(rgb_array)


def to_grayscale(image: np.ndarray) -> np.ndarray:
    if len(image.shape) == 2:
        return image
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def denoise(image: np.ndarray) -> np.ndarray:
    """Reduz ruído preservando bordas de texto."""
    return cv2.fastNlMeansDenoising(image, h=10, templateWindowSize=7, searchWindowSize=21)


def enhance_contrast(image: np.ndarray) -> np.ndarray:
    """Aumenta contraste local usando CLAHE (melhor que equalização global
    para documentos com iluminação irregular, típico de fotos de PDF)."""
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    return clahe.apply(image)


def _detect_skew_angle(gray_image: np.ndarray) -> float:
    """Estima o ângulo de inclinação do texto na imagem.

    Usa a técnica do retângulo mínimo (minAreaRect) sobre os pixels de
    primeiro plano. Retorna 0.0 quando não é possível estimar com
    confiança (por exemplo, imagem quase em branco).
    """
    # Inverte para que o texto (escuro) vire "primeiro plano" (branco).
    inverted = cv2.bitwise_not(gray_image)
    _, thresh = cv2.threshold(inverted, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)

    coords = cv2.findNonZero(thresh)
    if coords is None or len(coords) < 50:
        return 0.0

    angle = cv2.minAreaRect(coords)[-1]

    # cv2.minAreaRect retorna ângulos em [-90, 0); normalizamos.
    if angle < -45:
        angle = -(90 + angle)
    else:
        angle = -angle

    if abs(angle) > MAX_DESKEW_ANGLE:
        return 0.0

    return angle


def deskew(gray_image: np.ndarray) -> np.ndarray:
    """Corrige a inclinação do texto na imagem, quando detectável."""
    angle = _detect_skew_angle(gray_image)
    if angle == 0.0:
        return gray_image

    (height, width) = gray_image.shape[:2]
    center = (width // 2, height // 2)
    rotation_matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    rotated = cv2.warpAffine(
        gray_image,
        rotation_matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return rotated


def binarize(gray_image: np.ndarray) -> np.ndarray:
    """Aplica threshold adaptativo para separar texto do fundo."""
    return cv2.adaptiveThreshold(
        gray_image,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        blockSize=31,
        C=15,
    )


def resize_if_needed(image: np.ndarray) -> np.ndarray:
    """Aumenta a resolução de imagens pequenas para melhorar o OCR."""
    height, width = image.shape[:2]
    smaller_dimension = min(height, width)

    if smaller_dimension >= MIN_DIMENSION_FOR_OCR:
        return image

    scale = MIN_DIMENSION_FOR_OCR / max(smaller_dimension, 1)
    new_size = (int(width * scale), int(height * scale))
    return cv2.resize(image, new_size, interpolation=cv2.INTER_CUBIC)


def preprocess_for_ocr(image: Image.Image) -> Image.Image:
    """Executa o pipeline completo de melhoria de imagem para OCR.

    Recebe e retorna uma imagem PIL, para manter o restante do código
    desacoplado de detalhes do OpenCV.
    """
    try:
        cv_image = pil_to_cv2(image)
        gray = to_grayscale(cv_image)
        denoised = denoise(gray)
        contrasted = enhance_contrast(denoised)
        straightened = deskew(contrasted)
        binary = binarize(straightened)
        resized = resize_if_needed(binary)
        return cv2_to_pil(resized)
    except Exception as exc:
        raise OCRError(f"Falha no pré-processamento de imagem: {exc}") from exc
