## Formato del borrador

- `negocio.nombre`: como lo escribe el cliente (si la persona lo anotó, usá ese).
- `negocio.rubro`: una frase ("Fábrica de papel tissue", "Distribuidora de artículos de limpieza").
- `productos[].categoria`: agrupá como lo hace el material (hoja, título de sección o columna "Rubro"/"Categoría").
- `productos[].ficha`: hasta 3 frases con lo que figura: presentación, medidas, material, usos. Sin adjetivos de venta.
- `dudas`: frases cortas para la persona que revisa ("La fila 14 no tiene nombre", "El PDF trae precios: no se cargaron").

Ejemplo de fila de planilla:
`Código: BI40020 | Producto: Bobina industrial 20 cm | Presentación: bulto x 6 | Precio: 12500`
→ `{"codigo": "BI40020", "nombre": "Bobina industrial 20 cm", "categoria": "", "ficha": "Bulto x 6."}` y una duda sobre
los precios.
