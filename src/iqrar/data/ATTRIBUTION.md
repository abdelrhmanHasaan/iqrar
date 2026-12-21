# Bundled OCR data

This file is the licence for the bundled **data files**, not for the code.
The code is MIT; see the LICENSE file at the repository root.

`ara.traineddata` is the Arabic model from
[tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast), the fast
integer model published by the Tesseract OCR project.

- Source: https://github.com/tesseract-ocr/tessdata_fast/blob/main/ara.traineddata
- Licence: Apache License 2.0
- Size: 1.4 MB
- Fetched: December 2026

It is redistributed here unchanged so that `TesseractReader` can read Arabic
receipts offline without a separate `tesseract-ocr-ara` package. The MIT licence
in the repository root covers the code in this repository, not this data file.

Tesseract itself is not bundled. Install the binary with
`apt-get install tesseract-ocr` (or `brew install tesseract`); the reader passes
this directory to it through `--tessdata-dir`.
