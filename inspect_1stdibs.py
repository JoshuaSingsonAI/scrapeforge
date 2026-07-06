from fetchers import fetch_page
page = fetch_page('https://www.1stdibs.com/dealers/vn-vintage-and-modern/shop/', 'stealthy')
links = page.css("a")
for a in links:
    href = a.attrib.get('href', '')
    if '/furniture/' in href:
        print(f"HREF: {href}")
        print(f"CLASS: {a.attrib.get('class', '')}")
        print(f"DATA-TN: {a.attrib.get('data-tn', '')}")
        print("---")
