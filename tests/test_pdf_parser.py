import unittest
from unittest.mock import patch

import pymupdf

import pdf_parser


def text_pdf(text):
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    data = document.tobytes()
    document.close()
    return data


class PdfParserTest(unittest.TestCase):
    @patch(
        "pdf_parser.gemini_client.extract_syllabus",
        return_value={
            "course_name": "統計學",
            "grading": [
                {"name": "作業", "weight": 20},
                {"name": "期中考", "weight": 30},
                {"name": "期末考", "weight": 50},
            ],
            "exams": [{"name": "期末考", "date": "2027-01-10"}],
        },
    )
    def test_text_pdf_is_normalized_for_storage(self, extract):
        result = pdf_parser.parse_syllabus(text_pdf("統計學 作業 20% 期中考 30% 期末考 50%"))
        self.assertEqual(result["course_name"], "統計學")
        self.assertEqual(result["grading"], {"作業": 20, "期中考": 30, "期末考": 50})
        self.assertEqual(result["exams"][0]["date"], "2027-01-10")
        extract.assert_called_once()

    def test_image_only_pdf_is_rejected(self):
        document = pymupdf.open()
        document.new_page()
        data = document.tobytes()
        document.close()
        with self.assertRaisesRegex(ValueError, "可選取文字的 PDF"):
            pdf_parser.extract_pdf_text(data)


if __name__ == "__main__":
    unittest.main()
