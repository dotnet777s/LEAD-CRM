"""Leva para o .env do servidor o que o CRM novo precisa. Quem roda é o dono das chaves, no próprio computador:

    .venv\\Scripts\\python deploy\\enviar_chaves.py

Copia AUTOCERTO_URL e GEMINI_API_KEY do .env local, acrescenta os endereços do Studio e cria um STUDIO_TOKEN no servidor.
Nenhum valor é mostrado na tela. O que o servidor já tem preenchido não é alterado.
"""
import base64
import json
import subprocess
import sys
from pathlib import Path

SERVIDOR = "root@189.24.10.3"
ENV_LOCAL = Path(__file__).resolve().parent.parent / ".env"
COPIAR = ("AUTOCERTO_URL", "GEMINI_API_KEY")
FIXOS = {"CRM_URL": "http://127.0.0.1:8000", "STUDIO_URL": "/studio/", "CRM_LOGIN_URL": "/ir-studio/", "ESTOQUE_SINCRONIZAR_MIN": "15"}

NO_SERVIDOR = r'''
import json, secrets, sys
caminho = "/opt/adcrm/.env"
novos = json.load(sys.stdin)
novos["STUDIO_TOKEN"] = secrets.token_urlsafe(32)
linhas = open(caminho, encoding="utf-8-sig").read().splitlines()
tem = {l.split("=", 1)[0].strip(): i for i, l in enumerate(linhas) if "=" in l and not l.lstrip().startswith("#")}
for chave, valor in novos.items():
    i = tem.get(chave)
    if i is not None and linhas[i].split("=", 1)[1].strip():
        print("  mantido :", chave)
        continue
    if i is None:
        linhas.append(f"{chave}={valor}")
    else:
        linhas[i] = f"{chave}={valor}"
    print("  gravado :", chave)
with open(caminho, "w", encoding="utf-8", newline="\n") as f:
    f.write("\n".join(linhas) + "\n")
'''


def main():
    local = {}
    for linha in ENV_LOCAL.read_text(encoding="utf-8-sig").splitlines():
        if "=" in linha and not linha.lstrip().startswith("#"):
            chave, valor = linha.split("=", 1)
            local[chave.strip()] = valor.strip()
    faltando = [c for c in COPIAR if not local.get(c)]
    if faltando:
        sys.exit("Faltam no .env local: " + ", ".join(faltando))
    dados = {**{c: local[c] for c in COPIAR}, **FIXOS}
    codigo = base64.b64encode(NO_SERVIDOR.encode()).decode()
    comando = f"python3 -c \"import base64;exec(base64.b64decode('{codigo}'))\""
    r = subprocess.run(["ssh", SERVIDOR, comando], input=json.dumps(dados).encode())
    sys.exit(r.returncode)


if __name__ == "__main__":
    main()
