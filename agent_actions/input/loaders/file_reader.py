"""File reader for various file formats."""

import csv
from pathlib import Path

import defusedxml.ElementTree as DefusedET  # type: ignore[import-untyped]
import pypdf
from bs4 import BeautifulSoup
from docx import Document

from agent_actions.errors import AgentActionsError
from agent_actions.input.loaders.workbook import read_workbook
from agent_actions.processing.error_handling import ProcessorErrorHandlerMixin, in_the_project
from agent_actions.utils.repeated_keys import loads_file


class FileReader(ProcessorErrorHandlerMixin):
    """File reader for various file formats."""

    def __init__(self, file_path):
        super().__init__()
        self.file_path = file_path
        self.file_type = Path(file_path).suffix.lower()

    def read(self):
        """Read file based on file type."""
        file_type_handlers = {
            ".json": self._read_json,
            ".txt": self._read_text,
            ".md": self._read_text,
            ".csv": self._read_csv,
            ".pdf": self._read_pdf,
            ".xml": self._read_xml,
            ".docx": self._read_docx,
            ".xlsx": self._read_xlsx,
            ".html": self._read_html,
        }
        if self.file_type in file_type_handlers:
            try:
                return file_type_handlers[self.file_type]()
            except FileNotFoundError as e:
                self.handle_file_error(e, "read", self.file_path, file_type=self.file_type)
                raise
            except OSError as e:
                self.handle_file_error(e, "read", self.file_path, file_type=self.file_type)
                raise
            except Exception as e:
                operation = f"Read file {self.file_path} (type: {self.file_type})"
                self.handle_processing_error(
                    e, operation, file_path=self.file_path, file_type=self.file_type
                )
                raise
        else:
            error_context = {
                "file_path": self.file_path,
                "file_type": self.file_type,
                "operation": "read",
            }
            raise AgentActionsError(
                f"Unsupported file type: {self.file_type}", context=error_context
            )

    def _read_json(self):
        with open(self.file_path, encoding="utf-8-sig") as file:
            return loads_file(file.read(), in_the_project(self.file_path))

    def _read_text(self):
        with open(self.file_path, encoding="utf-8") as file:
            return file.read()

    def _read_csv(self):
        with open(self.file_path, encoding="utf-8-sig", newline="") as file:
            reader = csv.reader(file)
            return list(reader)

    def _read_pdf(self):
        with open(self.file_path, "rb") as file:
            reader = pypdf.PdfReader(file)
            # pypdf 5 ends some pages with a newline and pypdf 7 ends none,
            # so the pages are joined by one separator of our own.
            pages = ((page.extract_text() or "").rstrip("\n") for page in reader.pages)
            return "\n".join(text for text in pages if text)

    def _read_xml(self):
        tree = DefusedET.parse(self.file_path)
        root = tree.getroot()
        return (tree, root)

    def _read_docx(self):
        doc = Document(self.file_path)
        return "\n".join([para.text for para in doc.paragraphs])

    def _read_xlsx(self):
        return read_workbook(self.file_path)

    def _read_html(self):
        with open(self.file_path, encoding="utf-8") as file:
            soup = BeautifulSoup(file, "html.parser")
            return soup.get_text()
