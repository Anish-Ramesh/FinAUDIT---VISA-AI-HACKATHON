// Independent, in-browser verification of a FinAUDIT attestation (WebCrypto).
// Re-implements the server's canonical JSON (sorted keys, compact separators,
// integral floats as integers, non-ASCII escaped) so the fingerprint can be
// recomputed locally, then checks the RSA-PSS (SHA-256, salt 222) signature
// over "timestamp|fingerprint" with the published public key.

const escapeNonAscii = (s) => s.replace(/[\u007f-￿]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}`);

export function canonical(value) {
  if (value === null || value === undefined) return 'null';
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return 'NaN';
    return Number.isInteger(value) ? String(value) : String(value);
  }
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  if (typeof value === 'string') return escapeNonAscii(JSON.stringify(value));
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  const keys = Object.keys(value).sort();
  return `{${keys.map(k => `${escapeNonAscii(JSON.stringify(k))}:${canonical(value[k])}`).join(',')}}`;
}

const hex = (buf) => [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, '0')).join('');

export async function sha256Hex(text) {
  return hex(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text)));
}

function pemToDer(pem) {
  const b64 = pem.replace(/-----[^-]+-----/g, '').replace(/\s+/g, '');
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) out[i] = bin.charCodeAt(i);
  return out.buffer;
}

function b64ToBytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) out[i] = bin.charCodeAt(i);
  return out;
}

export async function verifyInBrowser(provenance, publicKeyPem, saltLength = 222) {
  const checks = [];
  if (!globalThis.crypto?.subtle) {
    return { valid: false, checks: [{ ok: false, detail: 'WebCrypto unavailable (needs https or localhost)' }] };
  }
  if (provenance.record) {
    const fp = await sha256Hex(canonical(provenance.record));
    checks.push({ ok: fp === provenance.fingerprint, detail: fp === provenance.fingerprint
      ? 'Recomputed SHA-256 of the attested record matches the fingerprint'
      : 'Attested record does not hash to the signed fingerprint' });
  }
  try {
    const key = await crypto.subtle.importKey('spki', pemToDer(publicKeyPem), { name: 'RSA-PSS', hash: 'SHA-256' },
      false, ['verify']);
    const ok = await crypto.subtle.verify({ name: 'RSA-PSS', saltLength }, key, b64ToBytes(provenance.signature),
      new TextEncoder().encode(`${provenance.timestamp}|${provenance.fingerprint}`));
    checks.push({ ok, detail: ok ? 'RSA-PSS signature verified in this browser (WebCrypto)'
      : 'Signature does not verify against the published key' });
  } catch (e) {
    checks.push({ ok: false, detail: `Could not verify signature: ${e.message}` });
  }
  return { valid: checks.every(c => c.ok), checks };
}
