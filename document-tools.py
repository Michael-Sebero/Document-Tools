#!/usr/bin/env python3

import os
import sys
import re
import codecs
import importlib
import shutil
import subprocess
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set, Tuple
from collections import defaultdict
from urllib.parse import unquote, urldefrag, urljoin, urlparse

def _pip_install(package: str) -> bool:
    """Install a package with this interpreter's pip, using --break-system-packages. Returns True on success."""
    print(f"Missing dependency '{package}' — installing...")
    try:
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--break-system-packages", package],
            check=True,
            capture_output=True,
            text=True,
        )
        return True
    except subprocess.CalledProcessError as e:
        print(f"  Failed to install '{package}': {e.stderr.strip() if e.stderr else e}")
        return False
    except OSError as e:
        print(f"  Could not run pip: {e}")
        return False


def _load(module_name: str, package: str):
    """Import a module when a feature first needs it, installing its package if missing."""
    try:
        return importlib.import_module(module_name)
    except ImportError:
        pass
    if _pip_install(package):
        importlib.invalidate_caches()
        try:
            return importlib.import_module(module_name)
        except ImportError as e:
            print(f"  Could not import '{module_name}': {e}")
    return None


def _load_pdf():
    """Import pypdf, or its predecessor PyPDF2 if only that is installed."""
    for name in ("pypdf", "PyPDF2"):
        try:
            return importlib.import_module(name)
        except ImportError:
            pass
    return _load("pypdf", "pypdf")


def get_key():
    """Get single keypress from terminal"""
    import termios
    import tty
    
    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        # One read returns a whole escape sequence, so a lone Esc does not block
        data = os.read(fd, 8)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
    
    if data in (b'\x1b[A', b'\x1bOA'):
        return 'UP'
    if data in (b'\x1b[B', b'\x1bOB'):
        return 'DOWN'
    if data[:1] in (b'\r', b'\n'):
        return 'ENTER'
    if data[:1] in (b'\x03', b''):  # Ctrl+C or closed terminal
        return 'CTRL_C'
    return data.decode(errors='replace')


def clear():
    """Clear terminal screen"""
    os.system('clear' if os.name != 'nt' else 'cls')


class Config:
    """Central configuration"""
    CHUNK_SIZE = 1 << 20
    OUTPUT_FOLDER = "Output"
    
    # File type definitions
    IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.svg', '.ico', '.heic', '.heif', '.webp', '.tif', '.tiff'}
    VIDEO_EXTS = {'.webm', '.mp4', '.mov', '.flv', '.avi', '.mkv', '.wmv', '.rmvb', '.3gp', '.m4v'}
    AUDIO_EXTS = {'.m4a', '.mp3', '.ogg', '.opus', '.flac', '.alac', '.wav', '.amr', '.aac', '.m4b', '.m4p'}
    DOCUMENT_EXTS = {'.txt', '.md', '.log', '.conf', '.doc', '.docx', '.pdf', '.ppt', '.pptx', 
                     '.xls', '.xlsx', '.odt', '.rtf', '.json', '.xml', '.yaml', '.yml', 
                     '.ini', '.cfg', '.properties', '.csv', '.tsv'}
    CODE_EXTS = {'.py', '.js', '.html', '.css', '.java', '.c', '.cpp', '.h', '.sh', '.bat', '.ps1', '.sql'}
    ARCHIVE_EXTS = {'.zip', '.tar', '.tgz', '.gz', '.bz2', '.xz', '.zst', '.rar', '.7z'}
    FONT_EXTS = {'.ttf', '.otf', '.woff', '.woff2', '.eot'}


class PathUtils:
    """Path and file utilities"""
    
    @staticmethod
    def get_valid_path(prompt: str = "Enter path: ", must_exist: bool = True) -> Optional[Path]:
        """Get and validate a path from user input"""
        path_str = input(prompt).strip().strip("'\"")
        if not path_str:
            return None
        
        path = Path(os.path.expanduser(path_str)).resolve()
        
        if must_exist and not path.exists():
            print(f"Error: Path does not exist: {path}")
            return None
        
        return path
    
    @staticmethod
    def ensure_unique(filepath: Path) -> Path:
        """Ensure filepath is unique by adding counter if needed"""
        if not os.path.lexists(filepath):
            return filepath
        
        stem = filepath.stem
        suffix = filepath.suffix
        parent = filepath.parent
        counter = 1
        
        while True:
            new_path = parent / f"{stem}_{counter}{suffix}"
            if not os.path.lexists(new_path):
                return new_path
            counter += 1
    
    @staticmethod
    def get_output_folder(base_path: Path) -> Path:
        """Create and return output folder path"""
        output = base_path / Config.OUTPUT_FOLDER
        output.mkdir(exist_ok=True)
        return output


class FileScanner:
    """File system scanning utilities"""
    
    @staticmethod
    def scan(location: Path, extensions: Optional[Set[str]] = None, recursive: bool = False) -> List[Path]:
        """Scan for files with specified extensions"""
        files = []
        
        if location.is_file():
            if extensions is None or location.suffix.lower() in extensions:
                files.append(location)
        elif location.is_dir():
            if recursive:
                for root, dirs, filenames in os.walk(location):
                    dirs[:] = [d for d in dirs if d != '.git']
                    for filename in filenames:
                        filepath = Path(root) / filename
                        if (extensions is None or filepath.suffix.lower() in extensions) and filepath.is_file():
                            files.append(filepath)
            else:
                for item in location.iterdir():
                    if item.is_file():
                        if extensions is None or item.suffix.lower() in extensions:
                            files.append(item)
        
        return sorted(files)


class UserInput:
    """User interaction utilities"""
    
    @staticmethod
    def yes_no(prompt: str, default: bool = False) -> bool:
        """Get yes/no response from user"""
        suffix = " [Y/n]: " if default else " [y/N]: "
        response = input(prompt + suffix).strip().lower()
        
        if not response:
            return default
        return response in {'y', 'yes'}
    
    @staticmethod
    def get_choice(prompt: str, valid_choices: List[str]) -> str:
        """Get a valid choice from user"""
        while True:
            choice = input(prompt).strip()
            if choice in valid_choices:
                return choice
            print(f"Invalid choice. Please enter one of: {', '.join(valid_choices)}")


class TextFile:
    """Encoding-aware access to plain text files"""

    BOMS = (
        (codecs.BOM_UTF8, 'utf-8-sig'),
        (codecs.BOM_UTF32_LE, 'utf-32'),
        (codecs.BOM_UTF32_BE, 'utf-32'),
        (codecs.BOM_UTF16_LE, 'utf-16'),
        (codecs.BOM_UTF16_BE, 'utf-16'),
    )

    @staticmethod
    def encoding(filepath: Path) -> Optional[str]:
        """Return the encoding that decodes the whole file, or None for binary files"""
        with open(filepath, 'rb') as f:
            head = f.read(4)
        for bom, name in TextFile.BOMS:
            if head.startswith(bom):
                return name

        decoders = {name: codecs.getincrementaldecoder(name)() for name in ('utf-8', 'cp1252')}
        with open(filepath, 'rb') as f:
            while True:
                chunk = f.read(Config.CHUNK_SIZE)
                if b'\0' in chunk:
                    return None
                for name in list(decoders):
                    try:
                        decoders[name].decode(chunk, final=not chunk)
                    except UnicodeDecodeError:
                        del decoders[name]
                if not chunk:
                    return next(iter(decoders), 'latin-1')

    @staticmethod
    def write(filepath: Path, data: bytes):
        """Replace a file's contents in one step, keeping its permissions"""
        filepath = filepath.resolve()
        fd, temp = tempfile.mkstemp(dir=filepath.parent, prefix='.document-tools-')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
            shutil.copymode(filepath, temp)
            os.replace(temp, filepath)
        except BaseException:
            os.unlink(temp)
            raise


class DocumentReader:
    """Read lines of text from plain text, PDF, Office and OpenDocument files"""

    WORD = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    DRAWING = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
    SHEET = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    ODF = '{urn:oasis:names:tc:opendocument:xmlns:text:1.0}'

    @staticmethod
    def lines(filepath: Path) -> Iterator[Tuple[object, str]]:
        """Yield (location, text) for each line, paragraph or cell"""
        readers = {
            '.pdf': DocumentReader._pdf,
            '.docx': DocumentReader._docx,
            '.pptx': DocumentReader._pptx,
            '.xlsx': DocumentReader._xlsx,
            '.odt': DocumentReader._odt,
        }
        reader = readers.get(filepath.suffix.lower())
        if reader:
            return reader(filepath)

        encoding = TextFile.encoding(filepath)
        if encoding is None:
            return DocumentReader._binary(filepath)
        return DocumentReader._text(filepath, encoding)

    @staticmethod
    def _text(filepath: Path, encoding: str) -> Iterator[Tuple[int, str]]:
        with open(filepath, 'r', encoding=encoding, errors='replace') as f:
            for number, line in enumerate(f, 1):
                yield number, line.rstrip('\n')

    @staticmethod
    def _binary(filepath: Path) -> Iterator[Tuple[str, str]]:
        """Readable text runs in legacy .doc/.xls/.ppt and other binary files"""
        data = filepath.read_bytes()
        for match in re.finditer(rb'(?:[\x20-\x7e\xa0-\xff]\0){4,}|[\x20-\x7e\xa0-\xff]{4,}', data):
            run = match.group()
            text = run.decode('utf-16-le') if run[1] == 0 else run.decode('cp1252', errors='replace')
            yield f"Byte {match.start()}", text

    @staticmethod
    def _pdf(filepath: Path) -> Iterator[Tuple[str, str]]:
        pdf = _load_pdf()
        if pdf is None:
            raise RuntimeError("PDF support needs the pypdf package")
        with open(filepath, 'rb') as f:
            reader = pdf.PdfReader(f)
            if reader.is_encrypted and not reader.decrypt(''):
                raise RuntimeError("PDF is password-protected")
            for page_num, page in enumerate(reader.pages, 1):
                for number, line in enumerate((page.extract_text() or '').splitlines(), 1):
                    yield f"Page {page_num}, Line {number}", line

    @staticmethod
    def _parts(archive: zipfile.ZipFile, pattern: str) -> List[str]:
        """Archive members matching a pattern, in numeric order (slide2 before slide10)"""
        found = [name for name in archive.namelist() if re.fullmatch(pattern, name)]
        return sorted(found, key=lambda name: (re.sub(r'\d+', '', name), int((re.findall(r'\d+', name) or [0])[-1])))

    @staticmethod
    def _join(element: ET.Element, ns: str) -> str:
        """Text of one paragraph, with tabs and line breaks kept"""
        pieces = []
        for node in element.iter():
            if node.tag == ns + 't':
                pieces.append(node.text or '')
            elif node.tag == ns + 'tab' and not node.attrib:
                pieces.append('\t')
            elif node.tag in (ns + 'br', ns + 'cr'):
                pieces.append(' ')
        return ''.join(pieces)

    @staticmethod
    def _docx(filepath: Path) -> Iterator[Tuple[str, str]]:
        ns = DocumentReader.WORD
        with zipfile.ZipFile(filepath) as archive:
            for part in ['word/document.xml'] + DocumentReader._parts(
                    archive, r'word/(?:header\d*|footer\d*|footnotes|endnotes|comments)\.xml'):
                label = "Paragraph" if part == 'word/document.xml' else f"{Path(part).stem.capitalize()}, Paragraph"
                for number, para in enumerate(ET.fromstring(archive.read(part)).iter(ns + 'p'), 1):
                    yield f"{label} {number}", DocumentReader._join(para, ns)

    @staticmethod
    def _pptx(filepath: Path) -> Iterator[Tuple[str, str]]:
        ns = DocumentReader.DRAWING
        with zipfile.ZipFile(filepath) as archive:
            for folder, label in (('slides/slide', 'Slide'), ('notesSlides/notesSlide', 'Notes')):
                for part in DocumentReader._parts(archive, rf'ppt/{folder}\d+\.xml'):
                    number = re.findall(r'\d+', part)[-1]
                    for line, para in enumerate(ET.fromstring(archive.read(part)).iter(ns + 'p'), 1):
                        yield f"{label} {number}, Line {line}", DocumentReader._join(para, ns)

    @staticmethod
    def _xlsx(filepath: Path) -> Iterator[Tuple[str, str]]:
        ns = DocumentReader.SHEET
        with zipfile.ZipFile(filepath) as archive:
            shared = []
            if 'xl/sharedStrings.xml' in archive.namelist():
                root = ET.fromstring(archive.read('xl/sharedStrings.xml'))
                shared = [DocumentReader._join(item, ns) for item in root.iter(ns + 'si')]
            for part in DocumentReader._parts(archive, r'xl/worksheets/sheet\d+\.xml'):
                sheet = Path(part).stem.capitalize()
                for cell in ET.fromstring(archive.read(part)).iter(ns + 'c'):
                    value = cell.findtext(ns + 'v', '')
                    if cell.get('t') == 's' and value:
                        value = shared[int(value)]
                    elif cell.get('t') == 'inlineStr':
                        value = DocumentReader._join(cell, ns)
                    if value:
                        yield f"{sheet} {cell.get('r', '?')}", value

    @staticmethod
    def _odt(filepath: Path) -> Iterator[Tuple[str, str]]:
        ns = DocumentReader.ODF
        with zipfile.ZipFile(filepath) as archive:
            root = ET.fromstring(archive.read('content.xml'))
        number = 0
        for para in root.iter():
            if para.tag in (ns + 'p', ns + 'h'):
                number += 1
                yield f"Paragraph {number}", ''.join(para.itertext())


class AudioProcessor:
    """Audio file processing operations"""

    @staticmethod
    def adjust_volume():
        """Adjust volume of audio files"""
        if not (shutil.which('ffmpeg') and shutil.which('ffprobe')):
            print("Error: ffmpeg is not installed")
            return

        input_path = PathUtils.get_valid_path("Enter file or directory path: ")
        if not input_path:
            return
        
        try:
            choice = UserInput.get_choice(
                "Choose option:\n1 = Reduce volume\n2 = Increase volume\nEnter 1 or 2: ",
                ['1', '2']
            )
            increase = (choice == '2')
            
            adjustment = float(input("Enter adjustment percentage (1-100): ").strip())
            if not (1 <= adjustment <= 100):
                print("Adjustment must be between 1 and 100")
                return
            
            AudioProcessor._process_files(input_path, adjustment, increase)
            
        except ValueError as e:
            print(f"Error: {e}")
    
    @staticmethod
    def _process_files(input_path: Path, adjustment: float, increase: bool):
        """Process audio files for volume adjustment"""
        base_dir = input_path.parent if input_path.is_file() else input_path
        audio_files = FileScanner.scan(input_path, Config.AUDIO_EXTS)

        if not audio_files:
            print("No audio files found")
            return

        output_folder = PathUtils.get_output_folder(base_dir)
        
        print(f"\nProcessing {len(audio_files)} files...\n")
        
        for filepath in audio_files:
            try:
                AudioProcessor._adjust_file(filepath, output_folder, adjustment, increase)
            except Exception as e:
                print(f"Error processing {filepath.name}: {e}")
        
        print("\nComplete!")
    
    @staticmethod
    def _adjust_file(filepath: Path, output_folder: Path, adjustment: float, increase: bool):
        """Scale the amplitude of an audio file by a percentage, keeping its codec, tags and cover"""
        output_path = output_folder / filepath.name

        factor = 1 + (adjustment if increase else -adjustment) / 100
        command = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(filepath), '-map', '0:a:0',
                   '-af', f'volume={factor:.6f}', *AudioProcessor._codec_args(filepath)]
        if filepath.suffix.lower() in {'.mp3', '.m4a', '.m4b', '.flac'}:
            command += ['-map', '0:v?', '-c:v', 'copy', '-disposition:v', 'attached_pic']
        command += ['-map_metadata', '0', str(output_path)]

        result = subprocess.run(command, capture_output=True, text=True, errors='replace')
        if result.returncode != 0:
            output_path.unlink(missing_ok=True)
            raise RuntimeError((result.stderr.strip().splitlines() or ["ffmpeg failed"])[-1])
        print(f"Saved: {output_path}")

    @staticmethod
    def _codec_args(filepath: Path) -> List[str]:
        """Encoder settings that match the source codec, bit rate and bit depth"""
        result = subprocess.run(
            ['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries',
             'stream=codec_name,sample_fmt,channels,bit_rate:format=bit_rate',
             '-of', 'default=noprint_wrappers=1', str(filepath)],
            capture_output=True, text=True, errors='replace'
        )
        info = {}
        for line in result.stdout.splitlines():
            key, _, value = line.partition('=')
            if value not in ('', 'N/A'):
                info.setdefault(key, value)

        codec = info.get('codec_name', '')
        if codec.startswith('pcm_'):
            return ['-c:a', codec]
        if codec in ('flac', 'alac') and 'sample_fmt' in info:
            return ['-c:a', codec, '-sample_fmt', info['sample_fmt']]

        encoders = {'mp3': 'libmp3lame', 'opus': 'libopus', 'vorbis': 'libvorbis', 'aac': 'aac',
                    'amr_nb': 'libopencore_amrnb'}
        args = ['-c:a', encoders[codec]] if codec in encoders else []
        if 'bit_rate' in info:
            bit_rate = int(info['bit_rate'])
            if codec == 'opus':
                bit_rate = min(bit_rate, 256000 * int(info.get('channels', 2)))
            args += ['-b:a', str(bit_rate)]
        return args


class DocumentProcessor:
    """Document processing operations"""
    
    @staticmethod
    def compare_documents():
        """Compare two documents and output differences"""
        file1 = PathUtils.get_valid_path("Enter first document path: ")
        file2 = PathUtils.get_valid_path("Enter second document path: ")
        
        if not file1 or not file2:
            return
        
        try:
            lines1 = DocumentProcessor._read_file(file1)
            lines2 = DocumentProcessor._read_file(file2)
            
            common = lines1.intersection(lines2)
            diff1 = lines1 - common
            diff2 = lines2 - common
            
            desktop = Path.home() / 'Desktop'
            output_path = (desktop if desktop.is_dir() else Path.home()) / "comparison_output.txt"
            
            DocumentProcessor._write_comparison(output_path, file1, file2, common, diff1, diff2)
            print(f"\nComparison saved to: {output_path}")
            
        except Exception as e:
            print(f"Error: {e}")
    
    @staticmethod
    def _read_file(filepath: Path) -> Set[str]:
        """Read the distinct non-blank lines of a document"""
        lines = (text.rstrip() for _, text in DocumentReader.lines(filepath))
        return {line for line in lines if line}

    @staticmethod
    def _write_comparison(output: Path, file1: Path, file2: Path, 
                         common: Set[str], diff1: Set[str], diff2: Set[str]):
        """Write comparison results to file"""
        border = "=" * 20
        
        with open(output, 'w', encoding='utf-8', errors='replace') as f:
            f.write(f"{border} Common Lines {border}\n")
            f.write('\n'.join(sorted(common)))
            
            f.write(f"\n\n{border} Only in {file1.name} {border}\n")
            f.write('\n'.join(sorted(diff1)))
            
            f.write(f"\n\n{border} Only in {file2.name} {border}\n")
            f.write('\n'.join(sorted(diff2)))


class DuplicateRemover:
    """Remove duplicate lines from files"""
    
    @staticmethod
    def remove_duplicates():
        """Remove duplicate lines and sort"""
        location = PathUtils.get_valid_path("Directory path: ")
        if not location:
            return
        
        recursive = UserInput.yes_no("Apply recursively?")
        
        files = FileScanner.scan(location, recursive=recursive)
        
        if not files:
            print("No files found")
            return
        
        print(f"\nProcessing {len(files)} files...\n")
        
        for filepath in files:
            try:
                DuplicateRemover._process_file(filepath)
            except Exception as e:
                print(f"Error processing {filepath}: {e}")
    
    @staticmethod
    def _process_file(filepath: Path):
        """Process single file to remove duplicates"""
        prefix = "output_"
        if filepath.name.startswith(prefix) and (filepath.parent / filepath.name[len(prefix):]).is_file():
            return

        encoding = TextFile.encoding(filepath)
        if encoding is None:
            print(f"Skipped binary file: {filepath.name}")
            return

        with open(filepath, 'r', encoding=encoding, newline='') as f:
            lines = f.readlines()

        # The last line may lack a newline, so compare lines without their endings
        newline = '\r\n' if lines and lines[0].endswith('\r\n') else '\n'
        unique_lines = sorted({line.rstrip('\r\n') for line in lines})

        output_path = filepath.parent / f"{prefix}{filepath.name}"

        with open(output_path, 'w', encoding=encoding, newline='') as f:
            f.writelines(line + newline for line in unique_lines)

        print(f"Processed: {filepath.name} → {output_path.name}")


class TextExtractor:
    """Extract text from images using OCR"""

    IMAGE_EXTS = Config.IMAGE_EXTS - {'.svg'}
    
    @staticmethod
    def extract_text():
        """Extract text from images in directory or single file"""
        if not (_load("PIL", "Pillow") and _load("pytesseract", "pytesseract")):
            print("Error: OCR libraries not installed")
            print("Run: pip install pytesseract pillow")
            return
        if not shutil.which('tesseract'):
            print("Error: The Tesseract OCR system package is not installed")
            return

        source = PathUtils.get_valid_path("Enter source (file or directory): ")
        if not source:
            return
        
        if source.is_file():
            TextExtractor._process_file(source)
        else:
            TextExtractor._process_directory(source)
    
    @staticmethod
    def _process_directory(directory: Path):
        """Process all images in directory"""
        images = FileScanner.scan(directory, TextExtractor.IMAGE_EXTS)
        
        if not images:
            print("No image files found")
            return
        
        print(f"\nProcessing {len(images)} images...\n")
        
        for filepath in images:
            print(f"\n{'='*70}")
            print(f"{filepath.name}")
            print('='*70)
            TextExtractor._extract_from_image(filepath)
    
    @staticmethod
    def _process_file(filepath: Path):
        """Process single image file"""
        if filepath.suffix.lower() not in TextExtractor.IMAGE_EXTS:
            print("Error: Not a supported image format")
            return
        
        print(f"\n{'='*70}")
        print(f"{filepath.name}")
        print('='*70)
        TextExtractor._extract_from_image(filepath)
    
    @staticmethod
    def _extract_from_image(filepath: Path):
        """Extract text from single image"""
        import pytesseract
        from PIL import Image, ImageOps, ImageSequence

        try:
            with Image.open(filepath) as img:
                # TIFF files can hold several scanned pages
                pages = ImageSequence.Iterator(img) if filepath.suffix.lower() in {'.tif', '.tiff'} else [img]
                text = '\n\n'.join(
                    pytesseract.image_to_string(ImageOps.exif_transpose(page)).strip() for page in pages
                ).strip()
            
            if text:
                print(text)
            else:
                print("[No text detected]")
        except Exception as e:
            print(f"Error: {e}")


class FileSearcher:
    """Search files for keywords"""
    
    @staticmethod
    def find_word():
        """Search directory for word in documents"""
        directory = PathUtils.get_valid_path("Enter directory to search: ")
        if not directory or not directory.is_dir():
            print("Error: Invalid directory")
            return
        
        keyword = input("Enter keyword to search for: ").strip()
        if not keyword:
            print("Error: No keyword provided")
            return
        
        print(f"\nSearching for '{keyword}' in {directory}...\n")
        
        results, total = FileSearcher._search_directory(directory, keyword)
        FileSearcher._display_results(results, total, keyword)
    
    @staticmethod
    def _search_directory(directory: Path, keyword: str) -> Tuple[Dict, int]:
        """Search all supported documents in directory"""
        pattern = re.compile(re.escape(keyword), re.IGNORECASE)
        results = defaultdict(lambda: defaultdict(list))
        total_matches = 0
        
        all_docs = Config.DOCUMENT_EXTS | Config.CODE_EXTS
        files = FileScanner.scan(directory, all_docs, recursive=True)
        
        print(f"Scanning {len(files)} files...")
        
        for filepath in files:
            matches = FileSearcher._search_file(filepath, pattern)
            if matches:
                results[str(filepath.parent)][filepath.name] = matches
                total_matches += len(matches)
        
        return results, total_matches
    
    @staticmethod
    def _search_file(filepath: Path, pattern: re.Pattern) -> List[Tuple[object, str]]:
        """Search single file for pattern"""
        matches = []

        try:
            for location, text in DocumentReader.lines(filepath):
                if pattern.search(text):
                    matches.append((location, text.strip()))
        except Exception as e:
            print(f"Error reading {filepath}: {e}")

        return matches

    @staticmethod
    def _display_results(results: Dict, total: int, keyword: str):
        """Display search results"""
        if not results:
            print("No matches found")
            return
        
        print(f"\nTotal matches: {total}")
        print("=" * 80)
        
        for directory, files in sorted(results.items()):
            print(f"\nDirectory: {directory}")
            print("-" * 80)
            for filename, matches in sorted(files.items()):
                print(f"  File: {filename}")
                for location, content in matches[:5]:  # Limit to 5 matches per file
                    print(f"    {location}: {content[:100]}")
                if len(matches) > 5:
                    print(f"    ... and {len(matches) - 5} more matches")
            print()


class KeywordProcessor:
    """Keyword-based file operations"""
    
    @staticmethod
    def extract_lines():
        """Extract lines containing keyword"""
        location = PathUtils.get_valid_path("Directory or file path: ")
        if not location:
            return
        
        keyword = input("Enter keyword: ").strip()
        if not keyword:
            print("Error: No keyword provided")
            return
        
        recursive = False
        if location.is_dir():
            recursive = UserInput.yes_no("Apply recursively?")
        
        files = FileScanner.scan(location, recursive=recursive)
        
        if not files:
            print("No files found")
            return
        
        print(f"\nProcessing {len(files)} files...\n")
        
        for filepath in files:
            try:
                KeywordProcessor._extract_from_file(filepath, keyword)
            except Exception as e:
                print(f"Error processing {filepath}: {e}")
    
    @staticmethod
    def _extract_from_file(filepath: Path, keyword: str):
        """Extract lines containing keyword from file"""
        suffix = "_filtered"
        source_stem = filepath.stem.removesuffix(suffix)
        if source_stem not in ('', filepath.stem) and filepath.with_stem(source_stem).is_file():
            return

        encoding = TextFile.encoding(filepath)
        if encoding is None:
            return

        with open(filepath, 'r', encoding=encoding, newline='') as f:
            filtered = [line for line in f if keyword in line]

        if filtered:
            output_path = filepath.with_stem(filepath.stem + suffix)
            with open(output_path, 'w', encoding=encoding, newline='') as f:
                f.writelines(filtered)
            print(f"Saved: {output_path}")

    @staticmethod
    def replace_keyword():
        """Replace keyword in files"""
        directory = PathUtils.get_valid_path("Directory path: ")
        if not directory or not directory.is_dir():
            print("Error: Invalid directory")
            return
        
        recursive = UserInput.yes_no("Apply recursively?")
        old_text = input("Text to replace: ").strip()
        new_text = input("Replace with: ").strip()
        
        if not old_text:
            print("Error: No text to replace provided")
            return
        
        files = FileScanner.scan(directory, recursive=recursive)
        modified = 0
        
        print(f"\nProcessing {len(files)} files...\n")
        
        for filepath in files:
            try:
                if KeywordProcessor._replace_in_file(filepath, old_text, new_text):
                    print(f"Modified: {filepath}")
                    modified += 1
            except Exception as e:
                print(f"Error: {filepath}: {e}")
        
        print(f"\nModified {modified} out of {len(files)} files")
    
    @staticmethod
    def _replace_in_file(filepath: Path, old_text: str, new_text: str) -> bool:
        """Replace text in single file, leaving its encoding and line endings unchanged"""
        encoding = TextFile.encoding(filepath)
        if encoding is None:
            return False

        data = filepath.read_bytes()
        # Codecs that keep the byte order mark as text, so it is written back as it was
        if encoding == 'utf-8-sig':
            encoding = 'utf-8'
        elif encoding in ('utf-16', 'utf-32'):
            encoding += '-le' if data[:1] == b'\xff' else '-be'

        content = data.decode(encoding)
        if old_text not in content:
            return False

        TextFile.write(filepath, content.replace(old_text, new_text).encode(encoding))
        return True


class FontExtractor:
    """Extract and download web fonts from URLs"""

    @staticmethod
    def extract_fonts():
        """Extract fonts from a webpage URL"""
        if not (_load("requests", "requests") and _load("bs4", "beautifulsoup4")):
            print("Error: Required libraries not installed.")
            print("Run: pip install requests beautifulsoup4")
            return

        url = input("Enter webpage URL: ").strip()
        if not url:
            print("Error: No URL provided")
            return

        if not url.startswith(('http://', 'https://')):
            url = 'https://' + url

        font_types = UserInput.get_choice(
            "Font formats to download:\n1 = TTF only\n2 = All formats (TTF, OTF, WOFF, WOFF2, EOT)\nEnter 1 or 2: ",
            ['1', '2']
        )
        all_formats = (font_types == '2')

        dest_folder = Path.home() / "Downloads" / "Fonts"
        dest_folder.mkdir(parents=True, exist_ok=True)

        print(f"\nFetching webpage: {url}\n")
        FontExtractor._extract_from_url(url, dest_folder, all_formats)

    @staticmethod
    def _get_target_extensions(all_formats: bool) -> Set[str]:
        """Return the set of font extensions to look for"""
        if all_formats:
            return {'.ttf', '.otf', '.woff', '.woff2', '.eot'}
        return {'.ttf'}

    FORMATS = {
        'truetype': '.ttf', 'opentype': '.otf', 'woff': '.woff',
        'woff2': '.woff2', 'embedded-opentype': '.eot'
    }

    @staticmethod
    def _extract_fonts_from_css(css_text: str, base_url: str, extensions: Set[str]) -> Dict[str, str]:
        """Map font URLs in CSS text to their file extension"""
        fonts = {}
        pattern = r"""url\(\s*(["']?)(.*?)\1\s*\)(?:\s*format\(\s*["']?([\w-]+))?"""

        for _, url, font_format in re.findall(pattern, css_text, re.IGNORECASE):
            if not url or url.lower().startswith('data:'):
                continue
            url = urldefrag(urljoin(base_url, url)).url
            ext = os.path.splitext(urlparse(url).path)[1].lower()
            if ext not in Config.FONT_EXTS:
                ext = FontExtractor.FORMATS.get(font_format.lower().replace('-variations', ''), '')
            if ext in extensions:
                fonts[url] = ext

        return fonts

    @staticmethod
    def _fetch_css(css_url: str, extensions: Set[str], seen: Set[str]) -> Dict[str, str]:
        """Collect font URLs from a stylesheet and the stylesheets it imports"""
        if css_url in seen or len(seen) >= 100:
            return {}
        seen.add(css_url)

        import requests
        try:
            response = requests.get(css_url, timeout=10)
            response.raise_for_status()
        except Exception as e:
            print(f"Warning: Could not fetch CSS from {css_url}: {e}")
            return {}
        return FontExtractor._scan_css(response.text, response.url, extensions, seen)

    @staticmethod
    def _scan_css(css_text: str, base_url: str, extensions: Set[str], seen: Set[str]) -> Dict[str, str]:
        """Collect font URLs from CSS text, following @import rules"""
        fonts = FontExtractor._extract_fonts_from_css(css_text, base_url, extensions)
        for _, url in re.findall(r"""@import\s+(?:url\(\s*)?(["']?)([^"')\s]+)\1""", css_text, re.IGNORECASE):
            fonts.update(FontExtractor._fetch_css(urljoin(base_url, url.rstrip(';')), extensions, seen))
        return fonts

    @staticmethod
    def _download_font(url: str, extension: str, dest_folder: Path) -> bool:
        """Download a single font file"""
        import requests
        try:
            response = requests.get(url, timeout=10)
            response.raise_for_status()

            filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', unquote(os.path.basename(urlparse(url).path)))
            if os.path.splitext(filename)[1].lower() not in Config.FONT_EXTS:
                filename = (filename.strip('.') or 'font') + extension

            filepath = dest_folder / filename
            if filepath.is_file() and filepath.read_bytes() == response.content:
                print(f"Already downloaded: {filepath.name}")
                return True

            filepath = PathUtils.ensure_unique(filepath)
            filepath.write_bytes(response.content)
            print(f"Downloaded: {filepath.name}")
            return True

        except Exception as e:
            print(f"Failed to download {url}: {e}")
            return False

    @staticmethod
    def _extract_from_url(url: str, dest_folder: Path, all_formats: bool):
        """Fetch a page and download all matching fonts"""
        import requests
        from bs4 import BeautifulSoup

        extensions = FontExtractor._get_target_extensions(all_formats)
        fonts: Dict[str, str] = {}
        seen: Set[str] = set()

        try:
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            soup = BeautifulSoup(response.content, 'html.parser')

            base_tag = soup.find('base', href=True)
            base = urljoin(response.url, base_tag['href']) if base_tag else response.url

            for style_tag in soup.find_all('style'):
                fonts.update(FontExtractor._scan_css(style_tag.string or '', base, extensions, seen))

            for link in soup.find_all('link', href=True):
                rel = {value.lower() for value in link.get('rel', [])}
                target = urljoin(base, link['href'])
                kind = link.get('as', '').lower() if 'preload' in rel else ''
                if 'stylesheet' in rel or kind == 'style':
                    fonts.update(FontExtractor._fetch_css(target, extensions, seen))
                elif kind == 'font':
                    ext = os.path.splitext(urlparse(target).path)[1].lower()
                    if ext in extensions:
                        fonts[urldefrag(target).url] = ext

            if not fonts:
                fmt_label = "fonts" if all_formats else "TTF fonts"
                print(f"No {fmt_label} found on this webpage.")
                return

            fmt_label = "font file(s)" if all_formats else "TTF font file(s)"
            print(f"Found {len(fonts)} {fmt_label}")
            print(f"Downloading to: {dest_folder}\n")

            success_count = sum(
                FontExtractor._download_font(font_url, ext, dest_folder)
                for font_url, ext in fonts.items()
            )

            print(f"\nSuccessfully downloaded {success_count}/{len(fonts)} fonts")
            print(f"Location: {dest_folder}")

        except Exception as e:
            print(f"Error: {e}")


def show_menu(commands: List[str], selected: int):
    """Display menu with highlighted selection"""
    clear()
    print("\033[1m  Document Tools\033[0m")
    print("  --------------\n")
    
    for i, cmd in enumerate(commands):
        if i == selected:
            print(f"\033[1m➤ {cmd}\033[0m\n")
        else:
            print(f"  {cmd}\n")


def run_command(cmd: str):
    """Execute the selected command"""
    clear()
    
    try:
        if cmd == "Change Audio Volume":
            AudioProcessor.adjust_volume()
        elif cmd == "Compare Documents":
            DocumentProcessor.compare_documents()
        elif cmd == "Remove Duplicate Lines":
            DuplicateRemover.remove_duplicates()
        elif cmd == "Extract Text from Images":
            TextExtractor.extract_text()
        elif cmd == "Find Text in Documents":
            FileSearcher.find_word()
        elif cmd == "Extract Lines by Keyword":
            KeywordProcessor.extract_lines()
        elif cmd == "Replace Text in Files":
            KeywordProcessor.replace_keyword()
        elif cmd == "Download Web Fonts":
            FontExtractor.extract_fonts()
        elif cmd == "Quit":
            clear()
            print("\n\033[1mExiting Document Tools\033[0m\n")
            sys.exit(0)
    except KeyboardInterrupt:
        print("\n\nOperation cancelled")
    except Exception as e:
        print(f"\nError: {e}")
        import traceback
        traceback.print_exc()
    
    input("\nPress Enter to return to menu...")


def main():
    """Main program loop"""
    if not sys.stdin.isatty():
        sys.exit("Error: Document Tools needs an interactive terminal")

    commands = [
        "Change Audio Volume",
        "Compare Documents",
        "Download Web Fonts",
        "Extract Lines by Keyword",
        "Extract Text from Images",
        "Find Text in Documents",
        "Remove Duplicate Lines",
        "Replace Text in Files",
        "Quit"
    ]
    
    selected = 0
    
    while True:
        show_menu(commands, selected)
        
        key = get_key()
        
        if key == 'UP':
            selected = (selected - 1) % len(commands)
        elif key == 'DOWN':
            selected = (selected + 1) % len(commands)
        elif key == 'ENTER':
            run_command(commands[selected])
        elif key == 'CTRL_C':
            clear()
            print("\n\033[1mExiting Document Tools\033[0m\n")
            break


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        clear()
        print("\n\033[1mExiting Document Tools\033[0m\n")
