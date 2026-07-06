import json
with open('configs/1stdibs.json') as f:
    c = json.load(f)
c['listing']['item_link_selector'] = "a[data-tn='item-tile-title-anchor']"
c['listing']['scroll_target_selector'] = "a[data-tn='item-tile-title-anchor']:last-of-type"
c['listing']['scroll_max_pages'] = 3
c['listing']['max_pages'] = 3

with open('configs/1stdibs_dealer.json', 'w') as f:
    json.dump(c, f, indent=4)
