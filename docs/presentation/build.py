"""Build the single-file deck: inlines the pptxgenjs bundle so the HTML works offline."""
from pathlib import Path
here = Path(__file__).parent
lib = (here.parent.parent / "backend/pptx_gen/node_modules/pptxgenjs/dist/pptxgen.bundle.js").read_text(encoding="utf8")
import re
lib = re.sub(r"^//# sourceMappingURL=.*$", "", lib, flags=re.M)   # never splitlines(): the bundle contains control characters inside strings
assert "</script" not in lib.lower()
html = (here / "deck.template.html").read_text(encoding="utf8").replace("/*__PPTXGENJS__*/", lib)
out = here / "QRadar-Health-Checkup-Platform-Executive-Presentation.html"
out.write_text(html, encoding="utf8")
print(out, round(out.stat().st_size / 1024), "KB")
