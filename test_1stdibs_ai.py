import json
with open('configs/1stdibs_dealer.json', 'r') as f:
    config = json.load(f)

# Keep listing dynamic so it can infinite scroll the dealer's shop
config['listing_fetcher'] = 'dynamic'

# Change extraction to stealthy to prevent Cloudflare/DataDome blocking the product pages
config['fetcher'] = 'stealthy'

# Enable AI Fallback
config['ai_fallback_enabled'] = True

with open('configs/1stdibs_ai_test.json', 'w') as f:
    json.dump(config, f, indent=2)
