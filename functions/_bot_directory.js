/* THE KEY DIRECTORY'S CONTENTS AND ITS SIGNATURE, served by
 * functions/.well-known/http-message-signatures-directory.js.
 * Written by `python3 scripts/bot_auth.py --sign-directory` (on the owner's Mac,
 * with the key); do not edit. Public material only: the public key, its
 * thumbprint and a signature. Signed 2026-12-20, good until 2027-12-20:
 * re-run the command before then (the watchdog raises it 45 days ahead). */
export const DIRECTORY = {
 "authority": "sledjobs.com",
 "created": 1797735349,
 "expires": 1829271349,
 "jwk": {
  "crv": "Ed25519",
  "kty": "OKP",
  "x": "ZXTwPJWzaPqlf1DC_S6wC8bAvzFLG080bEFMOllpDHI"
 },
 "keyid": "LYmt3xTMNmKFFKHReX24SjhkN8qjsSfoam8yKNlo9nY",
 "signature": "sig1=:VyZ/wJBGlK/qgTQzmRlBmvQ8qbO0TuWaYEVL9Ah5uc11JaUAcAdTKtrRASUIEWdRtOIDmKZ8f8+J4TWmhaJuDA==:",
 "signature_input": "sig1=(\"@authority\";req);alg=\"ed25519\";keyid=\"LYmt3xTMNmKFFKHReX24SjhkN8qjsSfoam8yKNlo9nY\";nonce=\"pLAt59nJqFGZVnoW0L4oPsF4ltzry0DiGhPSbiCYBCT3Fdn8Zmljubibzd/fOtP79jlKReRhmtbZxO5hBRbKVQ==\";tag=\"http-message-signatures-directory\";created=1797735349;expires=1829271349"
};
