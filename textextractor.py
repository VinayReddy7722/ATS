import logging
from docx import Document
import fitz  # PyMuPDF
from striprtf.striprtf import rtf_to_text
import docx2txt
from PIL import Image
from pdf2image import convert_from_path
import pytesseract
import os

# Configure logging
logging.basicConfig(filename='text_extractor.log', level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

def log_trace(func):
    def wrapper(*args, **kwargs):
        logging.debug(f"Entering {func.__name__}")
        result = func(*args, **kwargs)
        logging.debug(f"Exiting {func.__name__}")
        return result
    return wrapper

class TextExtractor:
    def __init__(self, file_path):
        self.file_path = file_path

    @log_trace
    def extract_text(self):
        if self.file_path.endswith('.docx') or self.file_path.endswith('.doc'):
            return self.extract_text_from_docx()
        elif self.file_path.endswith('.pdf'):
            return self.extract_text_from_pdf()
        elif self.file_path.endswith('.rtf'):
            return self.extract_text_from_rtf()
        elif self.file_path.endswith('.txt'):
            return self.extract_text_from_txt()
        else:
            return "Unsupported file format"

    @log_trace
    def extract_text_from_docx(self):
        """Extracts text from all parts of a .docx file, including headers and footers."""
        try:
            # docx2txt is generally better at getting everything.
            text = docx2txt.process(self.file_path)
            logging.info(f"Successfully extracted text from DOCX {self.file_path} using docx2txt.")
            return text
        except Exception as e:
            logging.error(f"docx2txt failed for {self.file_path}: {e}. Falling back to python-docx.")
            try:
                doc = Document(self.file_path)
                full_text = []
                # Body
                for para in doc.paragraphs:
                    full_text.append(para.text)
                # Tables
                for table in doc.tables:
                    for row in table.rows:
                        for cell in row.cells:
                            full_text.append(cell.text)
                
                # Headers and footers (more complex to access)
                # Note: This is a simplified way. Real headers/footers can be complex.
                for section in doc.sections:
                    for header in section.header.paragraphs:
                        full_text.append(header.text)
                    for footer in section.footer.paragraphs:
                        full_text.append(footer.text)

                text = '\n'.join(full_text)
                logging.info(f"Successfully extracted text from DOCX {self.file_path} using python-docx fallback.")
                return text
            except Exception as e_inner:
                logging.error(f"Fallback extraction for DOCX {self.file_path} also failed: {e_inner}")
                return "Could not extract text from DOCX."

    @log_trace
    def extract_text_from_pdf(self):
        """
        Extracts text from a PDF. First tries direct text extraction.
        If that yields little text, it falls back to OCR.
        """
        text = ""
        try:
            # 1. First, try direct text extraction with PyMuPDF
            doc = fitz.open(self.file_path)
            for page in doc:
                text += page.get_text()
            doc.close()
            logging.info(f"Successfully extracted text directly from {self.file_path}")

            # 2. If text is minimal, assume it's a scanned PDF and try OCR
            if len(text.strip()) < 100: # Heuristic: if less than 100 chars, it might be scanned
                logging.warning(f"Minimal text extracted from {self.file_path}. Attempting OCR fallback.")
                
                # Create a temporary directory for images if it doesn't exist
                temp_image_dir = "temp_pdf_images"
                if not os.path.exists(temp_image_dir):
                    os.makedirs(temp_image_dir)

                try:
                    images = convert_from_path(self.file_path, output_folder=temp_image_dir)
                    ocr_text = ""
                    for i, image in enumerate(images):
                        ocr_text += pytesseract.image_to_string(image)
                        os.remove(image.filename) # Clean up image file after processing
                    
                    # Only replace the original text if OCR found something substantial
                    if len(ocr_text.strip()) > len(text.strip()):
                        text = ocr_text
                        logging.info(f"OCR fallback succeeded for {self.file_path}.")
                    else:
                        logging.info(f"OCR text was not better than direct extraction for {self.file_path}.")
                
                except Exception as ocr_error:
                    logging.error(f"OCR processing failed for {self.file_path}: {ocr_error}")

        except Exception as e:
            logging.error(f"Could not process PDF {self.file_path}. Error: {e}")
            return "Could not extract text from PDF."
            
        return text

    @log_trace
    def extract_text_from_rtf(self):
        with open(self.file_path, 'r', encoding='utf-8', errors='ignore') as file:
            rtf_content = file.read()
            return rtf_to_text(rtf_content)

    @log_trace
    def extract_text_from_txt(self):
        with open(self.file_path, 'r', encoding='utf-8') as file:
            return file.read()

