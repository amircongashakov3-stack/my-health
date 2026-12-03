"""Local text recognition (OCR). Nothing leaves this server.

Engines:
* ``pdf_text``      — text already embedded in a PDF (exact, no OCR needed).
* ``macos_vision``  — Apple Vision framework, available on macOS only.
* ``tesseract``     — Tesseract OCR, for Linux/Windows servers.

Language correction is switched OFF so the engine reports what is written
instead of "fixing" unfamiliar words such as medicine names.
"""

import io
import logging
import sys
from dataclasses import dataclass, field

from django.conf import settings
from PIL import Image, ImageOps
from django.utils.translation import gettext, gettext_lazy

logger = logging.getLogger(__name__)

PREFERRED_LANGUAGES = ['en-US', 'ru-RU', 'uk-UA', 'tr-TR', 'de-DE']
MAX_OCR_SIDE = 4000
PDF_RENDER_SCALE = 2.5          # ~180 dpi
MIN_PDF_TEXT_CHARS = 25         # less than this = scanned PDF, run OCR instead


UNAVAILABLE_MESSAGE = (gettext_lazy('Photos and scanned PDFs cannot be read on this server because no text '
                       'recognition engine is installed. PDFs that contain text can still be read.'))


class OCRUnavailable(Exception):
    """No local OCR engine can be used on this server."""


class OCRFailed(Exception):
    """The engine ran but could not process the document."""


@dataclass
class OCRLine:
    text: str
    confidence: float  # 0..1
    page: int = 1
    # Optional position on the page, normalised 0..1 with origin top-left.
    # Engines fill it when they know it; table reconstruction (lab reports) uses it.
    x: float = None
    y: float = None
    w: float = None
    h: float = None

    @property
    def has_box(self):
        return None not in (self.x, self.y, self.w, self.h)


@dataclass
class OCRResult:
    engine: str
    lines: list = field(default_factory=list)
    # PDF pages that had no text layer and could not be OCR'd here (1-based).
    unread_pages: list = field(default_factory=list)

    @property
    def text(self):
        return '\n'.join(line.text for line in self.lines)

    @property
    def mean_confidence(self):
        if not self.lines:
            return 0.0
        return sum(line.confidence for line in self.lines) / len(self.lines)


# --------------------------------------------------------------- engines

class MacVisionEngine:
    name = 'macos_vision'
    label = gettext_lazy('Apple Vision (on this server)')

    @classmethod
    def is_available(cls):
        if sys.platform != 'darwin':
            return False
        try:
            import Vision  # noqa: F401
            from Foundation import NSData  # noqa: F401
        except ImportError:
            return False
        return True

    @classmethod
    def languages(cls):
        import Vision
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        supported, _ = request.supportedRecognitionLanguagesAndReturnError_(None)
        supported = [str(lang) for lang in (supported or [])]
        return [lang for lang in PREFERRED_LANGUAGES if lang in supported]

    @classmethod
    def recognise_png(cls, png_bytes, page=1):
        import Vision
        from Foundation import NSData

        data = NSData.dataWithBytes_length_(png_bytes, len(png_bytes))
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setUsesLanguageCorrection_(False)
        request.setRecognitionLanguages_(cls.languages())
        ok, error = handler.performRequests_error_([request], None)
        if not ok:
            raise OCRFailed(gettext('Vision could not read the image ({error}).').format(error=error))

        found = []
        for observation in request.results() or []:
            candidates = observation.topCandidates_(1)
            if not candidates:
                continue
            candidate = candidates[0]
            text = str(candidate.string()).strip()
            if not text:
                continue
            box = observation.boundingBox()  # normalised, origin bottom-left
            top = box.origin.y + box.size.height
            found.append((top, box.origin.x, OCRLine(
                text, float(candidate.confidence()), page,
                x=float(box.origin.x), y=float(1 - top), w=float(box.size.width), h=float(box.size.height))))
        # Reading order: top to bottom, then left to right (rows within ~1% height).
        found.sort(key=lambda item: (-round(item[0], 2), item[1]))
        return [line for _, _, line in found]

    @classmethod
    def recognise_cells(cls, png_bytes, page=1):
        # Vision observations are already separate text blocks with positions.
        return cls.recognise_png(png_bytes, page)


class TesseractEngine:
    """Tesseract OCR — the engine for Linux (and Windows) servers.

    Needs the ``tesseract`` program plus language data, e.g. on Debian/Ubuntu:
    ``apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus``, and the
    ``pytesseract`` Python package. Dictionary-based correction is disabled so
    unfamiliar medicine names are reported as read.
    """

    name = 'tesseract'
    label = gettext_lazy('Tesseract OCR (on this server)')
    LANG_CODES = {'en-US': 'eng', 'ru-RU': 'rus', 'uk-UA': 'ukr', 'tr-TR': 'tur', 'de-DE': 'deu'}
    CONFIG = '--psm 4 -c load_system_dawg=0 -c load_freq_dawg=0'

    @classmethod
    def is_available(cls):
        import shutil
        if not shutil.which('tesseract'):
            return False
        try:
            import pytesseract  # noqa: F401
        except ImportError:
            return False
        return True

    @classmethod
    def _installed_codes(cls):
        import pytesseract
        try:
            return set(pytesseract.get_languages(config=''))
        except Exception:  # pragma: no cover - broken install
            return set()

    @classmethod
    def languages(cls):
        installed = cls._installed_codes()
        return [lang for lang in PREFERRED_LANGUAGES if cls.LANG_CODES.get(lang) in installed]

    @classmethod
    def recognise_png(cls, png_bytes, page=1):
        import pytesseract
        installed = cls._installed_codes()
        codes = [code for code in cls.LANG_CODES.values() if code in installed] or ['eng']
        with Image.open(io.BytesIO(png_bytes)) as image:
            data = pytesseract.image_to_data(image, lang='+'.join(codes), config=cls.CONFIG,
                                             output_type=pytesseract.Output.DICT)
        lines = {}
        for i, word in enumerate(data.get('text', [])):
            word = (word or '').strip()
            try:
                conf = float(data['conf'][i])
            except (TypeError, ValueError):
                conf = -1
            if not word or conf < 0:
                continue
            key = (data['block_num'][i], data['par_num'][i], data['line_num'][i])
            entry = lines.setdefault(key, {'words': [], 'confs': [], 'top': data['top'][i], 'boxes': []})
            entry['words'].append(word)
            entry['confs'].append(conf / 100.0)
            if all(k in data for k in ('left', 'width', 'height')):
                entry['boxes'].append((data['left'][i], data['width'][i], data['height'][i]))
        ordered = sorted(lines.items(), key=lambda kv: (kv[1]['top'], kv[0]))
        # A line is only as reliable as its weakest word.
        return [OCRLine(cls._join(v), min(v['confs']), page) for _, v in ordered]

    @classmethod
    def recognise_cells(cls, png_bytes, page=1):
        """Table cells with positions (for lab tables): words of one line are
        split into cells at wide gaps, each with a box normalised to 0..1."""
        import pytesseract
        installed = cls._installed_codes()
        codes = [code for code in cls.LANG_CODES.values() if code in installed] or ['eng']
        with Image.open(io.BytesIO(png_bytes)) as image:
            width, height = image.size
            data = pytesseract.image_to_data(image, lang='+'.join(codes), config=cls.CONFIG,
                                             output_type=pytesseract.Output.DICT)
        if not all(k in data for k in ('left', 'top', 'width', 'height')):
            return cls.recognise_png(png_bytes, page)
        lines = {}
        for i, word in enumerate(data.get('text', [])):
            word = (word or '').strip()
            try:
                conf = float(data['conf'][i])
            except (TypeError, ValueError):
                conf = -1
            if not word or conf < 0:
                continue
            key = (data['block_num'][i], data['par_num'][i], data['line_num'][i])
            lines.setdefault(key, []).append((data['left'][i], data['top'][i], data['width'][i],
                                              data['height'][i], word, conf / 100.0))
        cells = []
        for words in lines.values():
            words.sort()
            gap_limit = 1.5 * (sorted(w[3] for w in words)[len(words) // 2] or 1)
            current = [words[0]]
            for prev, word in zip(words, words[1:]):
                if word[0] - (prev[0] + prev[2]) > gap_limit:
                    cells.append(current)
                    current = []
                current.append(word)
            cells.append(current)
        out = []
        for cell in cells:
            left = min(w[0] for w in cell)
            top = min(w[1] for w in cell)
            right = max(w[0] + w[2] for w in cell)
            bottom = max(w[1] + w[3] for w in cell)
            out.append(OCRLine(' '.join(w[4] for w in cell), min(w[5] for w in cell), page,
                               x=left / width, y=top / height, w=(right - left) / width,
                               h=(bottom - top) / height))
        out.sort(key=lambda l: (round(l.y, 2), l.x))
        return out

    @staticmethod
    def _join(entry):
        """Join words; a wide horizontal gap (a table column) becomes a double space."""
        words, boxes = entry['words'], entry['boxes']
        if len(boxes) != len(words) or not words:
            return ' '.join(words)
        height = sorted(b[2] for b in boxes)[len(boxes) // 2] or 1
        out = words[0]
        for prev, word, box in zip(boxes, words[1:], boxes[1:]):
            gap = box[0] - (prev[0] + prev[1])
            out += ('  ' if gap > 1.5 * height else ' ') + word
        return out


# Order matters for OCR_PROVIDER=auto: the first available engine is used.
ENGINES = {MacVisionEngine.name: MacVisionEngine, TesseractEngine.name: TesseractEngine}


def get_engine():
    """The configured local OCR engine, or None if none is usable."""
    choice = settings.OCR_PROVIDER
    if choice == 'none':
        return None
    if choice == 'auto':
        return next((engine for engine in ENGINES.values() if engine.is_available()), None)
    engine = ENGINES.get(choice)
    return engine if engine and engine.is_available() else None


# --------------------------------------------------------------- helpers

def _image_to_png(image):
    image = ImageOps.exif_transpose(image)  # respect phone camera rotation
    if image.mode not in ('RGB', 'L'):
        image = image.convert('RGB')
    image.thumbnail((MAX_OCR_SIDE, MAX_OCR_SIDE))
    buffer = io.BytesIO()
    image.save(buffer, 'PNG')
    return buffer.getvalue()


def pdf_text_lines(content):
    """Text embedded in a PDF, or [] if the PDF is a scan."""
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(content)
    lines = []
    try:
        for index in range(len(pdf)):
            textpage = pdf[index].get_textpage()
            text = textpage.get_text_bounded() or ''
            for raw in text.splitlines():
                cleaned = raw.strip()
                if cleaned:
                    lines.append(OCRLine(cleaned, 1.0, index + 1))
    finally:
        pdf.close()
    if sum(len(line.text) for line in lines) < MIN_PDF_TEXT_CHARS:
        return []
    return lines


def pdf_text_segments(content):
    """Positioned text runs of a PDF's text layer (for table reconstruction),
    or [] if the PDF is a scan."""
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(content)
    segments = []
    try:
        for index in range(len(pdf)):
            page = pdf[index]
            width, height = page.get_size()
            textpage = page.get_textpage()
            for r in range(textpage.count_rects()):
                left, bottom, right, top = textpage.get_rect(r)
                text = (textpage.get_text_bounded(left, bottom, right, top) or '').strip()
                if not text:
                    continue
                segments.append(OCRLine(' '.join(text.split()), 1.0, index + 1,
                                        x=left / width, y=1 - top / height,
                                        w=(right - left) / width, h=(top - bottom) / height))
    finally:
        pdf.close()
    if sum(len(s.text) for s in segments) < MIN_PDF_TEXT_CHARS:
        return []
    return segments


def _page_segments(page, index):
    width, height = page.get_size()
    textpage = page.get_textpage()
    out = []
    for r in range(textpage.count_rects()):
        left, bottom, right, top = textpage.get_rect(r)
        text = (textpage.get_text_bounded(left, bottom, right, top) or '').strip()
        if text:
            out.append((' '.join(text.split()), (left, bottom, right, top)))
    return out, (width, height)


def _normalise_box(box, size, rotation):
    """PDF user-space box -> 0..1 box (origin top-left) as the page is DISPLAYED,
    taking the page rotation into account."""
    left, bottom, right, top = box
    width, height = size
    x0, x1 = left / width, right / width          # unrotated, origin bottom-left
    y0, y1 = bottom / height, top / height
    if rotation == 90:      # displayed: x' = y, y' = x
        return y0, x0, y1 - y0, x1 - x0
    if rotation == 180:
        return 1 - x1, y0, x1 - x0, y1 - y0
    if rotation == 270:
        return 1 - y1, 1 - x1, y1 - y0, x1 - x0
    return x0, 1 - y1, x1 - x0, y1 - y0


def pdf_pages(content, layout):
    """Per page: (page_number, [OCRLine] from the text layer, has_text)."""
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(content)
    pages = []
    try:
        for index in range(len(pdf)):
            page = pdf[index]
            if layout:
                rotation = page.get_rotation() % 360
                segments, size = _page_segments(page, index)
                if rotation in (90, 270):
                    size = (size[1], size[0])   # get_size() is the displayed size
                # pdfium reports text rects in unrotated page space: normalise with
                # the unrotated size, then rotate to the displayed orientation.
                lines = []
                for text, box in segments:
                    x, y, w, h = _normalise_box(box, size, rotation)
                    lines.append(OCRLine(text, 1.0, index + 1, x=x, y=y, w=w, h=h))
            else:
                raw = page.get_textpage().get_text_bounded() or ''
                lines = [OCRLine(t.strip(), 1.0, index + 1) for t in raw.splitlines() if t.strip()]
            has_text = sum(len(line.text) for line in lines) >= MIN_PDF_TEXT_CHARS
            pages.append((index + 1, lines if has_text else [], has_text))
    finally:
        pdf.close()
    return pages


def pdf_page_images(content):
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(content)
    try:
        for index in range(len(pdf)):
            bitmap = pdf[index].render(scale=PDF_RENDER_SCALE)
            yield index + 1, bitmap.to_pil()
    finally:
        pdf.close()


# --------------------------------------------------------------- entry point

def recognise_document(content, content_type, layout=False):
    """Run local recognition. Raises OCRUnavailable / OCRFailed.

    ``layout=True`` returns positioned segments for PDFs with a text layer
    (used to rebuild tables); the default behaviour is unchanged."""
    if content_type == 'application/pdf':
        try:
            pages = pdf_pages(content, layout)
        except Exception as exc:  # pragma: no cover - damaged PDFs are rejected on upload
            raise OCRFailed(gettext('The PDF could not be read.')) from exc
        if any(has_text for _, _, has_text in pages):
            return _mixed_pdf(content, pages, layout)

    engine = get_engine()
    if engine is None:
        raise OCRUnavailable(UNAVAILABLE_MESSAGE)

    read = _reader(engine, layout)
    lines = []
    try:
        if content_type == 'application/pdf':
            for page, image in pdf_page_images(content):
                lines.extend(read(_image_to_png(image), page))
        else:
            with Image.open(io.BytesIO(content)) as image:
                lines = read(_image_to_png(image), 1)
    except OCRFailed:
        raise
    except Exception as exc:
        # Only the engine and error type are logged — never document text.
        logger.error('OCR engine %s failed (%s)', engine.name, type(exc).__name__)
        raise OCRFailed(gettext('Text recognition failed for this document.')) from exc
    return OCRResult(engine=engine.name, lines=lines)


def _reader(engine, layout):
    """Positioned cells for tables when the engine can give them."""
    return getattr(engine, 'recognise_cells', engine.recognise_png) if layout else engine.recognise_png


def _mixed_pdf(content, pages, layout=False):
    """Text-layer pages are read exactly; pages WITHOUT a text layer (scans
    inside the same PDF) are OCR'd when an engine exists, otherwise reported
    in ``unread_pages`` instead of being skipped silently."""
    missing = [number for number, _, has_text in pages if not has_text]
    engine = get_engine() if missing else None
    ocr_lines, unread = {}, []
    if missing and engine is None:
        unread = missing
    elif missing:
        try:
            for number, image in pdf_page_images(content):
                if number in missing:
                    ocr_lines[number] = _reader(engine, layout)(_image_to_png(image), number)
        except OCRFailed:
            raise
        except Exception as exc:
            logger.error('OCR engine %s failed (%s)', engine.name, type(exc).__name__)
            raise OCRFailed(gettext('Text recognition failed for this document.')) from exc
    lines = []
    for number, page_lines, has_text in pages:
        lines.extend(page_lines if has_text else ocr_lines.get(number, []))
    name = 'pdf_text' if not ocr_lines else f'pdf_text+{engine.name}'
    return OCRResult(engine=name, lines=lines, unread_pages=unread)


def status():
    """What local recognition can do here. PDFs with a text layer are always
    readable; photos and scanned PDFs need an OCR engine."""
    engine = get_engine()
    if engine is not None:
        message = gettext('{label}. The document does not leave MY HEALTH.').format(label=engine.label)
    else:
        message = UNAVAILABLE_MESSAGE
    return {
        'available': True,
        'images': engine is not None,
        'engine': engine.name if engine else None,
        'label': engine.label if engine else None,
        'languages': engine.languages() if engine else [],
        'pdf_text_layer': True,
        'message': message,
    }
