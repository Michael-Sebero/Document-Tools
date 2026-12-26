<p align="center">
	<img src="https://i.postimg.cc/jdVWtNrG/document-tools.png" />

## How to Install

```
pip install pypdf pytesseract pillow requests beautifulsoup4

git clone https://github.com/Michael-Sebero/Document-Tools

python3 /home/$USER/Document-Tools/document-tools.py
```

## Change Audio Volume
This raises or lowers the volume of audio files by a percentage and saves the results to an `Output` folder. Requires `ffmpeg`.

## Compare Documents
This compares two documents and lists the similarities and differences to an output file.

## Download Web Fonts
This fetches a webpage and downloads all fonts found in its stylesheets to `~/Downloads/Fonts/`. Supports TTF only or all formats (TTF, OTF, WOFF, WOFF2, EOT).

## Extract Lines by Keyword
This looks for keywords in a file and extracts lines where they're found to an output file.

## Extract Text from Images
This extracts text from an image or a directory full of images. Requires `tesseract`.

## Find Text in Documents
This looks in a given directory recursively for keywords in documents and tells you where you can find them.

## Remove Duplicate Lines
This detects duplicate lines in a file, removes them and then saves the changes to an output file.

## Replace Text in Files
This replaces keywords in a file.
