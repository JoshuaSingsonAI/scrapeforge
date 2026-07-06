from scrapling import StealthyFetcher
from scrapling.engines.toolbelt.proxy_rotation import ProxyRotator

rotator = ProxyRotator(proxies=["http://user:pass@1.1.1.1:8080", "http://user:pass@2.2.2.2:8080"])
try:
    fetcher = StealthyFetcher(auto_match=True, proxy_rotator=rotator)
    print("Success")
except Exception as e:
    print(f"Error: {e}")
