"""Model discovery and offline-ready embedded OCR. No system installation needed."""
import hashlib, os, shutil
import sys
from functools import lru_cache
from pathlib import Path

ROOT=Path(__file__).resolve().parent
MODEL_BASE='https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/'
MODELS={
    'eng.traineddata':'7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2',
    'rus.traineddata':'e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225',
}

def locate_tessdata(explicit=None):
    exe=shutil.which('tesseract')
    paths=[explicit,os.environ.get('TESSDATA_PREFIX'),str(ROOT/'tessdata'),str(Path(exe).parent/'tessdata') if exe else None, '/usr/share/tesseract-ocr/5/tessdata', str(Path(os.environ.get('ProgramFiles','C:/Program Files'))/'Tesseract-OCR/tessdata')]
    for value in paths:
        if value and all((Path(value)/(lang+'.traineddata')).is_file() for lang in ('rus','eng')):
            return str(Path(value))
    return None

def embedded_tessdata_path(tessdata):
    """Use a path Windows builds of the embedded Tesseract can open."""
    path = os.fspath(tessdata)
    if sys.platform != 'win32' or path.isascii():
        return path

    # The native OCR library uses narrow file APIs. A relative path works even
    # when the project directory or Windows profile contains non-ASCII text.
    try:
        relative = os.path.relpath(path)
        if relative.isascii():
            return relative
    except ValueError:
        # Relative paths cannot cross Windows volumes.
        pass

    # Also support launching the CLI from another directory when the volume
    # provides short names. GetShortPathNameW may return the unchanged path.
    import ctypes
    get_short_path = ctypes.WinDLL('kernel32', use_last_error=True).GetShortPathNameW
    get_short_path.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
    get_short_path.restype = ctypes.c_uint32
    absolute = os.path.abspath(path)
    size = get_short_path(absolute, None, 0)
    if size:
        short = ctypes.create_unicode_buffer(size)
        length = get_short_path(absolute, short, size)
        if 0 < length < size and short.value.isascii():
            return short.value
    return path

def prepare_models():
    """Distribution includes the models; source-only checkout fetches pinned files once.
    TLS + exact hashes, no execution or system-wide changes. Failure is nonfatal.
    """
    folder=ROOT/'tessdata'
    folder.mkdir(exist_ok=True)
    for name,digest in MODELS.items():
        p=folder/name
        if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()==digest:continue
        from data_collector import download
        body,_,_=download(MODEL_BASE+name,['raw.githubusercontent.com'])
        if hashlib.sha256(body).hexdigest()!=digest:raise ValueError('OCR model SHA-256 mismatch: '+name)
        temp=p.with_name(name+'.tmp');temp.write_bytes(body);temp.replace(p)
    return str(folder)

@lru_cache(maxsize=4)
def embedded_ready(tessdata):
    if not tessdata:return False
    try:
        # Probe the same compiled engine and languages as the real scan parser.
        from PIL import Image,ImageDraw,ImageFont
        from scan_table import read_words_embedded
        img=Image.new('RGB',(480,120),'white')
        ImageDraw.Draw(img).text((20,25),'ABC 123',font=ImageFont.load_default(size=38),fill='black')
        return bool(read_words_embedded(img,tessdata))
    except Exception:return False

def status():
    from scan_table import locate_tesseract
    data=locate_tessdata();external=bool(locate_tesseract());embedded=embedded_ready(data)
    return {'available':bool(data) and (external or embedded),'engine':external or embedded,
            'languages':bool(data),'external':external,'embedded':embedded,
            'backend':'TESSERACT_CLI' if external and data else 'PYMUPDF_TESSERACT' if embedded else 'NONE'}

if __name__=='__main__':
    try:
        # Existing system language packs also work; only prepare if missing.
        # Check bundled bytes even when no network is needed for the package.
        if (ROOT/'tessdata').is_dir() or not locate_tessdata():prepare_models()
    except Exception as e:print('OCR language setup:',str(e))
    print('OCR:',status(),flush=True)
