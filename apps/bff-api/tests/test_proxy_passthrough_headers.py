"""30 Nov 2026: the proxy keeps a PDF's file name and the GRN print record headers, and nothing else."""
import httpx

from src.services.http_client import passthrough_headers


def test_only_the_pdf_and_print_headers_pass():
    upstream = httpx.Headers({"Content-Disposition": 'inline; filename="GRNs-2.pdf"', "X-Grn-Count": "2", "X-Print-Ref": "abc",
                              "Set-Cookie": "token=x", "Server": "uvicorn", "Content-Length": "10"})
    assert passthrough_headers(upstream) == {"content-disposition": 'inline; filename="GRNs-2.pdf"', "x-print-ref": "abc", "x-grn-count": "2"}
    assert passthrough_headers(httpx.Headers({})) == {}
