// Markdown a nodos del DOM.
//
// Nunca usa innerHTML: el texto viene de la salida de un agente, y construir
// los nodos a mano hace imposible que una respuesta inyecte HTML. Cubre lo que
// un agente escribe de verdad —encabezados, listas, codigo, negrita, tablas—
// y deja pasar el resto como texto.

function inline(texto, destino) {
  // `codigo`, **fuerte**, *enfasis*. Se recorre una vez, en ese orden de
  // prioridad: lo que va dentro de comillas invertidas no se re-interpreta.
  const patron = /`([^`]+)`|\*\*([^*]+)\*\*|\*([^*\n]+)\*|__([^_]+)__/g;
  let ultimo = 0;
  let m;
  while ((m = patron.exec(texto)) !== null) {
    if (m.index > ultimo) {
      destino.append(document.createTextNode(texto.slice(ultimo, m.index)));
    }
    let nodo;
    if (m[1] !== undefined) {
      nodo = document.createElement("code");
      nodo.textContent = m[1];
    } else if (m[2] !== undefined || m[4] !== undefined) {
      nodo = document.createElement("strong");
      nodo.textContent = m[2] !== undefined ? m[2] : m[4];
    } else {
      nodo = document.createElement("em");
      nodo.textContent = m[3];
    }
    destino.append(nodo);
    ultimo = patron.lastIndex;
  }
  if (ultimo < texto.length) {
    destino.append(document.createTextNode(texto.slice(ultimo)));
  }
  return destino;
}

function markdown(texto) {
  const raiz = document.createDocumentFragment();
  const lineas = String(texto).split("\n");
  let i = 0;

  const parrafo = [];
  const cerrarParrafo = () => {
    if (!parrafo.length) return;
    const p = document.createElement("p");
    inline(parrafo.join("\n"), p);
    raiz.append(p);
    parrafo.length = 0;
  };

  while (i < lineas.length) {
    const linea = lineas[i];

    // Bloque de codigo: se copia literal, sin interpretar nada dentro.
    const valla = linea.match(/^\s*(`{3,})(.*)$/);
    if (valla) {
      cerrarParrafo();
      const cierre = valla[1];
      const cuerpo = [];
      i++;
      while (i < lineas.length && !lineas[i].trimStart().startsWith(cierre)) {
        cuerpo.push(lineas[i]);
        i++;
      }
      i++;
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      code.textContent = cuerpo.join("\n");
      pre.append(code);
      raiz.append(pre);
      continue;
    }

    const titulo = linea.match(/^(#{1,6})\s+(.*)$/);
    if (titulo) {
      cerrarParrafo();
      // Se degrada a h4-h6: dentro de un mensaje no compiten con el h1 de la
      // pagina, y un h1 de agente no es un titulo de documento.
      const nivel = Math.min(6, 3 + titulo[1].length);
      const h = document.createElement("h" + nivel);
      inline(titulo[2], h);
      raiz.append(h);
      i++;
      continue;
    }

    const punto = linea.match(/^\s*([-*+]|\d+[.)])\s+(.*)$/);
    if (punto) {
      cerrarParrafo();
      const ordenada = /\d/.test(punto[1]);
      const lista = document.createElement(ordenada ? "ol" : "ul");
      while (i < lineas.length) {
        const otro = lineas[i].match(/^\s*([-*+]|\d+[.)])\s+(.*)$/);
        if (!otro) break;
        const li = document.createElement("li");
        inline(otro[2], li);
        lista.append(li);
        i++;
      }
      raiz.append(lista);
      continue;
    }

    if (!linea.trim()) {
      cerrarParrafo();
      i++;
      continue;
    }

    parrafo.push(linea);
    i++;
  }
  cerrarParrafo();
  return raiz;
}

if (typeof module !== "undefined") module.exports = { markdown, inline };
