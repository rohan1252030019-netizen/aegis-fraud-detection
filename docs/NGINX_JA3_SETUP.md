# Trusted Reverse-Proxy JA3 TLS Fingerprinting Guide

AEGIS computes TLS JA3 fingerprint signals safely without sniffing TLS packets inside FastAPI:

1. **TLS Termination Layer ([docker/nginx/ja3-proxy.conf](../docker/nginx/ja3-proxy.conf)):**
   - Use an Nginx build with `nginx-ssl-ja3` (or Envoy / HAProxy equivalent) to compute the 32-character lowercase hex MD5 JA3 hash during the TLS handshake.
   - Overwrite any client-supplied `X-JA3-Hash` header unconditionally using the proxy TLS variable (`proxy_set_header X-JA3-Hash $http_ssl_ja3_hash;`) and attach a shared internal secret (`proxy_set_header X-Proxy-Secret "${AEGIS_JA3_PROXY_SHARED_SECRET}";`).

2. **AEGIS API Environment Configuration (`.env`):**
   ```env
   ENABLE_JA3_SIGNAL=true
   JA3_TRUSTED_PROXIES=172.18.0.0/16
   JA3_PROXY_SHARED_SECRET=<32+ random secret matching nginx>
   JA3_SHARED_WINDOW_SECONDS=3600.0
   JA3_SHARED_MIN_ACCOUNTS=3
   JA3_ROTATION_WINDOW_SECONDS=3600.0
   JA3_ROTATION_MIN_DISTINCT=4
   JA3_CONFIG_PATH=config/ja3_fingerprints.json
   ```

3. **Spoofing Defenses & PII Hygiene ([apps/api/app/core/ja3.py](../apps/api/app/core/ja3.py)):**
   - When `ENABLE_JA3_SIGNAL=false` (default), headers are ignored completely.
   - Even when enabled, `extract_trusted_ja3_hash()` **fails closed** unless every configured policy (`JA3_TRUSTED_PROXIES` CIDR and/or `JA3_PROXY_SHARED_SECRET` constant-time match) passes.
   - Values not matching `^[0-9a-f]{32}$` are rejected.
   - Logs & audit entries pass through `mask_ja3_for_log()` (`ml/features/privacy.py`) producing pseudonymous salted `ja3_<hash>` tokens.

4. **Risk Policy Boundary:**
   - Popular browser JA3 hashes listed in `config/ja3_fingerprints.json` (`popular_browser_allowlist`) are excluded from `SHARED_JA3_ACCOUNTS` and `JA3_KNOWN_AUTOMATION`.
   - Combined JA3 temporal rule contributions are capped at `<= 25.0` points so JA3 acts strictly as a weak-to-moderate supporting signal and never triggers high-confidence flags alone.
