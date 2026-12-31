import re
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile


def declare_dimension(content: bytes, reference: str) -> bytes:
    """The same workbook with another size declared for its one worksheet."""
    output = BytesIO()
    with ZipFile(BytesIO(content)) as source, ZipFile(output, "w", ZIP_DEFLATED) as out:
        for name in source.namelist():
            body = source.read(name)
            if name == "xl/worksheets/sheet1.xml":
                body, count = re.subn(
                    rb'<dimension ref="[^"]*"',
                    f'<dimension ref="{reference}"'.encode(),
                    body,
                )
                assert count == 1
            out.writestr(name, body)
    return output.getvalue()
