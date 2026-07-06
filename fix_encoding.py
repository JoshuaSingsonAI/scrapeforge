import os
import glob
from pathlib import Path

files_to_fix = [
    'cli.py',
    'harvester.py',
    'extractor.py',
    'downloader.py',
    'ai_enricher.py'
]

replacements = {
    '✓': 'OK',
    '—': '-',
    '⚠': '!',
    '→': '->',
    '✗': 'X',
    '…': '...',
    '×': 'x',
    '•': '*'
}

for filename in files_to_fix:
    path = Path(filename)
    if path.exists():
        content = path.read_text(encoding='utf-8')
        for old_char, new_char in replacements.items():
            content = content.replace(old_char, new_char)
        path.write_text(content, encoding='utf-8')
        print(f"Fixed {filename}")
