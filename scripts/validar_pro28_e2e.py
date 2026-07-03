"""
Validación end-to-end de PRO-28: generar-ficha -> guardar-ficha -> Neo4j.

Requiere: backend FastAPI corriendo, Ollama corriendo, Neo4j (Docker) corriendo.
Uso: python scripts/validar_pro28_e2e.py [--api-url http://127.0.0.1:8000]
"""
import json
import sys
import urllib.request

API = sys.argv[sys.argv.index("--api-url") + 1] if "--api-url" in sys.argv else "http://127.0.0.1:8000"

TEXTO_FICHA = """Autor: Jean Aristeguieta

Nombres: Jean
Apellidos: Aristeguieta
Sexo: Femenino
Fecha de nacimiento: 1940
Lugar de nacimiento: Guasipati, Bolivar, Venezuela

Actividad relevante que haya realizado el autor: Poetisa de la generacion del paisaje guayanes. Diplomatica y difusora cultural.

Tematica principal desarrollada en su obra: El rio Orinoco, la selva y el misticismo regional.

Genero principal cultivado: Poesia

Titulo: Gemas de Guayana
Genero: Poesia
Fecha de publicacion: 1964
Lugar de publicacion: Ciudad Bolivar
Editorial: Imprenta del Estado Bolivar
Idioma original: Espanol

Titulo: Canto al Orinoco
Genero: Poesia
Fecha de publicacion: 1971
Lugar de publicacion: Caracas
Editorial: Editorial Arte
Idioma original: Espanol

Critica: Arturo Uslar Pietri (1975). «La geografia lirica de Jean Aristeguieta». Diario El Nacional, Papel Literario, Caracas.
"""


def post(path: str, payload: dict, timeout: int = 300) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{API}{path}", data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def main() -> int:
    print(f"[1/2] POST {API}/api/generar-ficha ...")
    ficha = post("/api/generar-ficha", {"texto": TEXTO_FICHA, "modelo": "llama3", "nombre_autor": "Jean Aristeguieta"})
    autor = ficha.get("autor", {})
    print(f"   -> autor: {autor.get('nombres')} {autor.get('apellidos')}")
    print(f"   -> obras: {len(autor.get('obras', []))} | criticas: {len(autor.get('criticas', []))}")
    print(f"   -> chunks: {len(ficha.get('chunks', []))}")

    print(f"\n[2/2] POST {API}/api/guardar-ficha ...")
    resultado = post("/api/guardar-ficha", {"ficha": ficha})
    print(f"   -> {json.dumps(resultado, ensure_ascii=False)}")

    print("\nOK: pipeline generar-ficha -> guardar-ficha completado sin errores.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        raise SystemExit(1)
