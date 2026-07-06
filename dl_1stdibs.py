from fetchers import fetch_page
page = fetch_page('https://www.1stdibs.com/furniture/lighting/floor-lamps/floor-lamp-paavo-tynell-taito/id-f_47544072/', 'stealthy')
html = page.html_content if hasattr(page, 'html_content') else ""
if not html and hasattr(page, 'body'):
    html = page.body.decode('utf-8') if isinstance(page.body, bytes) else page.body

with open('debug2.html', 'w', encoding='utf-8') as f:
    f.write(html)
