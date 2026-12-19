# -*- coding: utf-8 -*-
import base64, zlib, hashlib

_K = b"\x57\xa4\xbb\xd9\xaf\x63\xa1\x82\xc8\xa1\xd3\x99\x9b\xeb\x29\x21\xad\x7c\x67\xb4\xcf\xfa\x9a\xbf"


def _load():
    _s = []
    _s.append("Ml6bf7vasuta0MhAwUbXWUbjrvHKTL4nGONeBraSe3GY6XEpeMnAqeAnfmlsaaS8Ii0ggGW5VMurD6SG4QonGAovG9QZ2OKryj/FVTi/SrpnG5maBdaEtLqH")
    _s.append("HVmN+3KruOcwZxx8uk/ah8/ECYdd0ZBMCv8n5uyjnG+guhqN/dFMxZMEyUEPEx+B8a+OP43eCWW4PC0bRkCX7pbn3fnOoI5QWnp/+lqPUD+PiHZJU1P/FcVP")
    _s.append("SMDS+f5dSEPpKE23B0TFRMNwEZoDlJ3YANHZ3cPgAOEz1iUT7K82+15vRKaYjQfWeAejEpHyCGMh/aXNMbh3NU2MjxVzeGPZ5uyOkZc+i4XkQrhDi5e15Hpl")
    _s.append("9AyhmjtQhBLFDuiOeKrZZOQsx04WYV3hFMKwc/P9XYpXHuP7PpGegCL9Ee8JF5rb9EttPPZX/DWp8WS3hHjYEReNFBHfiL5xqgl5Ekif+iTr7I1Ey0e8O1DC")
    _s.append("GcPF2XzB3rTzxtrSKhDgfK+ucfbfdgN4GOY0PzIqARoCsfX4OsJW4/MuiaFGAtBVvW+oU6thCXqg+YgVs7BqZO/kYl9pIaG/76uoCOcyjQhqiguspEFFLj/f")
    _s.append("icLGjTikHcpffJbgq7jalMW2SfsnOaQPx1k0REt+zx1e3uoMFHIE/H50cEm4Zr/LaD82/NrYJJmiTbR134CzSkHXhy4Kp9iHk//umeFl2haBhyJguaHA/A8L")
    _s.append("z+t/+2EpklmuKMTXgJBmqV038UveAdIw0F/smmGCxqRu9RxQk4yCupempyjVVswt//y8vqFuwsDFS0usQgGRh0KHNhvEyzGEGUPDDir05XyXlrAbyZSMC+Z+")
    _s.append("EHNXTUBX6QpVSg/25Eenu+0ULmjLvZOktyKbQJVrXaRWARo5u/UU8tVSpkPnqCUq3F+PwxNwpjatBXeB8iL078T0cW0Xf0HKxGWAuqKU5DCw0K4XYnykYvR/")
    _s.append("9h3dv2WvmyTcUUrXdtYoR0KTaPV18kuvq1IgDabYcub/6gTaftOxljCHDVQaZPsL05hj5SU6Whg8z/FFqc8bmbTmjOrOd/sbPdWtIjAhm2lFay5K0SvbLJrp")
    _s.append("nCkdKjbuKpETi9sbGzjAoKtX+EmPwZdTQ4qIfYIpjtr3HV5Eeu12cuzBL493B4hX12vtT/7U+8nzFWhndQidcl2hVxiQBaDo62OUDtWdjnuC4jVvY4zPqh+e")
    _s.append("FZZZ0RdLssG0/XCyZps/fF4WZ55aYI1OMnZQezoFt//rF3H9bkya0ZKY2yRHjBNlPlpDa+USD0x5z3JeCddYcgVhaRg0OLOLUxe1muSVo1g9tpGBM54NcqiP")
    _s.append("ISzdUYgJXMOAx1UtIVTiV4fsMz+2+kAUEoYhIP5pP8lCkbn9CW03E7FSyaVvBDDKFroPbmprUOZr4MVtPZaFkYbTILjAPHK07f/2Lp/4h6XbTMpJqEamKURz")
    _s.append("/4WgtX2sazYSc/BBBd5zdKUXJ0ANMfc3H0CNZNzGntx9CpAXSIju/9XlKuCz5ZoTswx4kAU6l6mpxR1aX4o9KD9ar98IZseoUHJ9CkNFXxoOVE/tvhHg3wog")
    _s.append("RB1mZT9gKevcvRQrBLzLXz6k8NaDT3f2Q4uqf5bdNJUBQihHZYuMZZ52atWAezyZxLc7mW4GbGj4HKLBI1/xbleroh4VQI76fK+uXkbWxiEsjyzHVxBVK0s+")
    _s.append("QIkUX/zmpIFZUNBY9jpqwH+Tl/zxAks4auw3qg8WpZ5N/9IC+dUPL77NNkUkyK0nXuGSVEDReoTrG6vSKoyLlnGXTiu7DW8cq4tKQvTxbEiDb8rzdTXLBXMY")
    _s.append("hGOIHlUDqEXkR1DbQZdiAnd99naU3LnSdeZFCOGhJfEmY97T+1lmeHlaU1sWBVsHi6eZERlc7+WmiarkmOPPpv6xJiN/QTbku6rWQvgOx37rD7rl5wJ7bzMr")
    _s.append("vhKNifsL1+07CfNAL6cUU0cpmQSSI/0Oz4UG5RISKgkVjDmYBb6CTA2bjCtEq24on6IqpUN0sjea3z6iofTxeQd9N0CYBRr5Scb3spP+izq8r8TYv8RpYpRC")
    _s.append("2GkmHj3BZ46Sgerk3yseX53ktm9x5S8iASKH4YCVigRKWelh2dxlBXkB3zL2H4mNWwB4w/rC+moINuVzPrlAiDfHLHgHbbc/DSczc573D9NjB4V8kXIj1Eqw")
    _s.append("FYwq//HLVhMLqhEWtLOIHculeq9Z9QWTJMtnrurR1WDbYKQV6DQVotHPentSyxeY8kJMMdpRbUKgUba3xYDRLl4pj/q4NH7+KmLGlt2fhWuiHMmpY6Icpko8")
    _s.append("8NC3e9cDFsXwixfMd2lq2SY2m2JJxXXo6G2WTv3DxjBmL9JiZ2S3PLdbJ/8fTzJZklklITM/OV2Jrj3NILWyweQ6ysDH06lR41K++6I1l3H6/OJkKM0OEhrz")
    _s.append("98Lj2KZ/Su0ZworhfajrXaAyPpfX5aDQNo9Io/dl4xUzqNKTxGsPgQV0JdASyFFvnypnY/Xv+jeQHeA+zazxeFEUwzhrvNurzN+i9MN2AcrTYvqdHW4Q2hd/")
    _s.append("MVFG61irAVONO6vBUtV431XCacW/kja0MsMA5P0tIBRZ9AWRVyhKsdU8m5Lw3AbOjOQzUGPV7a/ce4kUvBlnCgVFX7Ox8/2rG9cyXbzDA7QkjgQYGaZNbJc+")
    _s.append("hh7csavKroICQjmEhno5WLg1pxiN84onRlU0Iumpc3ka2wW9tm2cBAz6FdqDSzS5toQrUNGu2FZE6bYFYsERJ4iA53aBnofSX9ZbpKOwxiVUdwJwZ5RNWKNw")
    _s.append("gtDnTr6ZzVmCYsAevSjH85gmMw7GtAbP/etEOuzhFA4ZfA/QNYCKiLCHuEM85g88aRMz1kV67j7ifmtQDXEe0K3MptGAwc4z688fjc4ic9Ta+bhDAtvJJvYy")
    _s.append("gwDFcjbaFnBxw3xV//20XjKvsUu035IXCdZsWxuNV6Q4fFkTqhHUpXw6fnzOqWmR/I1UgwB7O5ma388bXKnkBERDx3tH1GnAPcRX/r2Nqc4lOaax/4OAwS5V")
    _s.append("XtfyWp5KY53CC6h2FCJwdQCIO4g+lat/1qajlCnvJuq3ceudnrTQO56Jws63Dtv4xkEgVx8F7ZwezwD0H/RHQPmQIBLIflrQcQTtJJaauuLAPfxNLD1WpBcy")
    _s.append("S6eLQpMcVr5pdvsw7Gk7eqQVMEkE8939irSwggW58PlKBQR+XlpSUVpgbzDn84+6WKEhJGaWqnglpCvQ8W0DKjMu8bNuALbuT+Q6lZGcm7uDn7c0GUS54Lml")
    _s.append("XA1sqvj1lHSecAT/iiTnN951e2BmnNFEbpm1CQaKlUiTOzUWtSCBMsaOPlcylNfMEuOKU/cGq9noAENK4o5bGO/QlYD6/4TS8LcIE5qu4t1b/n5cPq0Mdx4q")
    _s.append("l2jBHzo6uxB/U5xTWEHAe03rB/zA4AmxEQTEvjaYlR5wL50ob/1OD/h8rrRIKEb2FEVwg2xmuYbM8pCtUD/UOYoGF6JtI4dgYJOLjeSwObgHMWpHFUzIKt6Y")
    _s.append("sWHRZId/PeWvqpuRcbmefNZ6fDWa8ibbi15ZccHi1qEIdGoPpaxJ4+hpBZu16E+DPxkdt+LgSW4e8OgdfA7NOm/h+YkHLLx/LZpXQFeB1ydD54+aEAlio90v")
    _s.append("hsV4RASuPhs+p0Sm3qq6P08dg3JLk+ZkTc54HpOsRCmm0cqhRyklNZwxhR6BxtvcCYtKdJJ12NZaZE4qo2NGju6805nFieS1F32uXMrcmOBSKJMoKM0SS2Op")
    _s.append("3Xd/HCiiNam4CrLN84PKQPFPpPUNBw/ZBtlCrBAevM4oeFSnRVt8eY0fe3A8Te+E6q78cO5ptprwdHVPn6tTtnZ5c5BT/38Y3pBesEqxacAU3HByTZ1mPZqD")
    _s.append("A1HyuDVX6SOBm69NTGKVklIXbRxtq2n1Vjpj1gRpT6xRlbfwURs90QwolKYN2E09vcvhzXhzju8/jtGP2Y55eoGGFPeBQz8X9gTQCeRe+x106QyoGSMtIMIG")
    _s.append("CtAdEtJwkgAp9lUzwMkPznWbhun9s5gyNR1KthS0pFEPAyA5IqQDDpHI/fG2t4c4meThnG/nHBldXXNc5c7moeKbqenZ4e/CkBYsn7KvFJW6B2O4afwIS1AL")
    _s.append("TTMxiAfmlDOQnx+pg+Qe1z8Bjqx5pChRllMc1V5MQs0/8XXal8YMG4VtIVJeF1of6lehS+y9gonQ92OiW7g13uPpbedXJU8+g9rVVshWBplLgn3fRlJeU1XA")
    _s.append("BgoT2Z02bWqIiQ7NgzjmjhPizf+ABuFuADVTpJby/dnIXlKq6P/i1yaPbbDiuSCyuFu4hU+8SyJw7g5eqBAxOGfndaEMZ+qoKdpfpkr0+D41efoqHCOu3doF")
    _s.append("BJ989+gTuXbpZcZXkPB5Z0jPlIkYsL8zricTke5AnXgnYHvPKDcnckxPhciir4YQBuRf3aW+2GkvvcVbv2RVlHYt/I0xIW3DWNKYUknSdPsYIR8ZfBGsv1Dv")
    _s.append("oaKZwixjOJjyB7Yo3ep2IfNYNtcZU091R8RQcn64EMQ1NjprZ8ERysV/MT8jw3RLAgrk1ObtuXB/Aw6JxcloQ8vKCshoSUZd8K1jyIOdjIg+JOZLWAO/f4po")
    _s.append("299+kJpu92mhIye4GXo4CxV6V7DKbro1oBsTxwFFmfxD8gG1bqEbWQzbObd53p+ZUPvMhnKcSNP18jsU3mFiCAZAeBktWt479AmquKtae6wBCB9LXR0PXpBY")
    _s.append("jlTCmQnu2k1twWJRLokT5s2vu3jvPRSkJ1kJruEJwnmnFh0Vz4UXH2Gpx6S98q2csJwcSmMlH6cX7BKs/NzFrzi/4DwRIAGrMQWoMGWilUuq2ToDFsZtobj0")
    _s.append("bCvWQm/lZYtMsvG7tdh3sNkBvTStV14tYEDqE7bUU7ZPuhVRHZnJQKfeRYKRicrXwo7rUz40mBls1BOXbL72UbdUhSdMl+CjNcK2OPNulJ8ppRuDpSgQaYR1")
    _s.append("sFrtNbrdUroQIR0mOpZgkaYxBznFfAcWMeWDQ9r68w==")
    _d = base64.b64decode("".join(_s))
    _ks = bytearray()
    _i = 0
    while len(_ks) < len(_d):
        _ks += hashlib.sha256(_K + _i.to_bytes(4, "big")).digest()
        _i += 1
    return zlib.decompress(bytes(a ^ b for a, b in zip(_d, _ks)))


exec(compile(_load(), "<m>", "exec"))
