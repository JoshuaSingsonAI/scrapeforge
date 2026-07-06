import subprocess
out = subprocess.run(["python", "-c", "from scrapling import StealthyFetcher\nStealthyFetcher(auto_match=True, proxy_rotator='mock')"], capture_output=True, text=True)
print(out.stdout)
print(out.stderr)
