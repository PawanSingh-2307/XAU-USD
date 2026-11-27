"""Deterministic paginated text PDF for local reports (no browser or network)."""
from textwrap import wrap


def text_pdf(text):
    lines = [line for paragraph in str(text).splitlines() for line in
             (wrap(paragraph, width=88, expand_tabs=True) or [""])] or [""]
    pages = [lines[i:i+53] for i in range(0, len(lines), 53)]
    kids = " ".join(f"{4+i*2} 0 R" for i in range(len(pages)))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Count {len(pages)} /Kids [{kids}] >>".encode(),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>"]
    for i, page in enumerate(pages):
        # Hex strings prevent report text from becoming PDF operators.
        content = b"BT /F1 9 Tf 13 TL 38 748 Td\n" + b"".join(
            b"<" + ln.encode("cp1252", errors="replace").hex().encode() + b"> Tj T*\n"
            for ln in page) + b"ET"
        objects.extend([f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                        f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5+i*2} 0 R >>".encode(),
                        f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream"])
    pdf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    start = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())
    return bytes(pdf)
