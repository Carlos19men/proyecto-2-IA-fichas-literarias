"""Genera 3 .docx con contenido REAL de Venezuela (verificable en Wikipedia)
pero usando la plantilla que espera el extractor del proyecto.
"""
import os
from docx import Document

DEST = r"C:\Users\santi\Desktop"

# Datos de Andres Eloy Blanco: https://es.wikipedia.org/wiki/Andr%C3%A9s_Eloy_Blanco
FICHA_AUTOR = """Autor: Andres Eloy Blanco
Nombres: Andres Eloy
Apellidos: Blanco Meano
Sexo: Masculino
Fecha de nacimiento: 1896
Lugar de nacimiento: Cumana, Sucre, Venezuela
Fecha de fallecimiento: 1955
Lugar de fallecimiento: Ciudad de Mexico, Mexico

Actividad relevante que haya realizado el autor: Poeta, humorista, abogado y politico venezolano.
Presidio la Asamblea Constituyente de 1946 y fue Ministro de Relaciones Exteriores.

Tematica principal desarrollada en su obra: Poesia popular, humor, identidad venezolana,
la figura maternal y los temas sociales del pueblo.

Genero principal cultivado: Poesia

Titulo: Angelitos negros
Genero: Poesia
Fecha de publicacion: 1948
Lugar de publicacion: Caracas
Editorial: Ediciones Suma
Idioma original: Espanol

Critica: Mariano Picon Salas (1955). Sobre la poesia de Andres Eloy Blanco.
Revista Nacional de Cultura, Caracas.
"""

# Datos de Teresa de la Parra: https://es.wikipedia.org/wiki/Teresa_de_la_Parra
FICHA_AUTOR_2 = """Autor: Teresa de la Parra
Nombres: Ana Teresa
Apellidos: Parra Sanojo
Sexo: Femenino
Fecha de nacimiento: 1889
Lugar de nacimiento: Paris, Francia
Fecha de fallecimiento: 1936
Lugar de fallecimiento: Madrid, Espana

Actividad relevante que haya realizado el autor: Escritora venezolana considerada una de las
principales voces de la narrativa hispanoamericana del siglo XX.

Tematica principal desarrollada en su obra: La condicion de la mujer, la vida burguesa
caraquena, la memoria familiar y la infancia.

Genero principal cultivado: Novela

Titulo: Ifigenia
Genero: Novela
Fecha de publicacion: 1924
Lugar de publicacion: Paris
Editorial: Editorial Franco-Iberoamericana
Idioma original: Espanol

Critica: Julieta Fombona (1982). Teresa de la Parra: la voz de una mujer moderna.
Monte Avila Editores, Caracas.
"""

# Leyenda de La Sayona: https://es.wikipedia.org/wiki/La_Sayona
FICHA_MITOS = """Mitos y leyendas
Titulo: La Sayona
Comunidad creadora: Tradicion oral de los Llanos venezolanos
Lugar de difusion: Estado Guarico, Venezuela
Idioma original: Espanol
Tema principal del mito o leyenda: Aparicion femenina vengativa que castiga la infidelidad masculina.
Texto completo del mito o leyenda: Cuenta la tradicion llanera que La Sayona era una mujer
llamada Melissa que, al descubrir el engano de su esposo con su propia madre, incendio la
casa donde ellos dormian y luego mato a su madre. Antes de morir, esta la maldijo condenandola
a vagar eternamente por los caminos persiguiendo a los hombres infieles. Se aparece en las
noches oscuras como una mujer bellisima vestida de blanco, pero al acercarse el hombre
descubre un rostro cadaverico y colmillos afilados.
"""

# Datos de la revista El Cojo Ilustrado: https://es.wikipedia.org/wiki/El_Cojo_Ilustrado
FICHA_REVISTA = """Revista: El Cojo Ilustrado
Titulo: El Cojo Ilustrado
Fecha de primer numero: 1892
Fecha de ultimo numero: 1915
Numeros publicados: 552 numeros
Lugar de publicacion: Caracas
Director: Jesus Maria Herrera Irigoyen
Secciones: Literatura, ciencia, arte, cronica, poesia, ensayo
Idioma original: Espanol
"""


def crear_docx(nombre: str, texto: str) -> str:
    doc = Document()
    for linea in texto.split("\n"):
        doc.add_paragraph(linea)
    ruta = os.path.join(DEST, nombre)
    doc.save(ruta)
    tam = os.path.getsize(ruta)
    print(f"OK -> {ruta}  ({tam} bytes)")
    return ruta


if __name__ == "__main__":
    crear_docx("prueba_autor_AndresEloyBlanco.docx", FICHA_AUTOR)
    crear_docx("prueba_autor_TeresaDeLaParra.docx", FICHA_AUTOR_2)
    crear_docx("prueba_mito_LaSayona.docx", FICHA_MITOS)
    crear_docx("prueba_revista_ElCojoIlustrado.docx", FICHA_REVISTA)
    print("\nListos en el Escritorio.")
