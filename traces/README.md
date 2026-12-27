# Trazas de demostración

Exportadas de Langfuse con `python evals/export_traces.py`. Cada JSON tiene todas las
observaciones de una consulta: entradas, salidas, tokens, costo y tiempos. Los emails de
empleados están enmascarados y los nombres son ficticios.

## HR: cobertura de la prepaga

[`01-hr.json`](01-hr.json) · traza `c2dce841cf154317b2821f49ff7a87a9` · USD 0.000632

```
nubbix-desk
  router  USD 0.000101
  especialista HR
    limites
    modelo
      llm  USD 0.000224
    confirmar
    tools
      search_knowledge
    limites
    modelo
      llm  USD 0.000307
    validar
```

## IT: clave de Google Workspace

[`02-it.json`](02-it.json) · traza `75f315b768da46858ccf5e0f2021f87b` · USD 0.000819

```
nubbix-desk
  router  USD 0.000107
  especialista IT
    limites
    modelo
      llm  USD 0.000272
    confirmar
    tools
      search_knowledge
      search_knowledge
    limites
    modelo
      llm  USD 0.000440
    validar
```

## Finance: compra de un software de USD 5.000

[`03-finance.json`](03-finance.json) · traza `9a71107cc19d4e329f008cce44da4159` · USD 0.000788

```
nubbix-desk
  router  USD 0.000113
  especialista Finance
    limites
    modelo
      llm  USD 0.000256
    confirmar
    tools
      search_knowledge
      search_knowledge
    limites
    modelo
      llm  USD 0.000419
    validar
```

## Cruza HR y Finance: dos especialistas en paralelo

[`04-cruza-dominios.json`](04-cruza-dominios.json) · traza `6b40b63909654a87a2210c0ef94771ca` · USD 0.001454

```
nubbix-desk
  router  USD 0.000153
  especialista HR
    limites
    modelo
      llm  USD 0.000222
    confirmar
    tools
      search_knowledge
    limites
    modelo
      llm  USD 0.000296
    validar
  especialista Finance
    limites
    modelo
      llm  USD 0.000289
    confirmar
    tools
      search_knowledge
      search_knowledge
    limites
    modelo
      llm  USD 0.000495
    validar
```

## Crear un ticket: pausa, aprobación y creación por MCP

[`05-ticket-aprobado.json`](05-ticket-aprobado.json) · traza `77a66d05ff644a51959dc9e544f6cf1e` · USD 0.000569

```
nubbix-desk
  router  USD 0.000104
  especialista IT  [DEFAULT] espera la confirmación del empleado
    limites
    modelo
      llm  USD 0.000232
    confirmar  [DEFAULT] espera la confirmación del empleado
nubbix-desk
  especialista IT
    confirmar
    tools
      create_ticket
    limites
    modelo
      llm  USD 0.000233
    validar
```

## Crear un ticket: pausa y rechazo

[`06-ticket-rechazado.json`](06-ticket-rechazado.json) · traza `aaa27534f4d7460fb09d53e4a63059c0` · USD 0.000623

```
nubbix-desk
  router  USD 0.000101
  especialista IT  [DEFAULT] espera la confirmación del empleado
    limites
    modelo
      llm  USD 0.000276
    confirmar  [DEFAULT] espera la confirmación del empleado
nubbix-desk
  especialista IT
    confirmar
    tools
      create_ticket  [WARNING]
    limites
    modelo
      llm  USD 0.000246
    validar
```

## Consultar un ticket por MCP

[`07-estado-de-ticket.json`](07-estado-de-ticket.json) · traza `5264b5af16644dc59ac56d1c463b03e0` · USD 0.000563

```
nubbix-desk
  router  USD 0.000102
  especialista Finance
    limites
    modelo
      llm  USD 0.000225
    confirmar
    tools
      get_ticket_status
    limites
    modelo
      llm  USD 0.000237
    validar
```

## Fuera de alcance: no llama a ningún especialista

[`08-fuera-de-alcance.json`](08-fuera-de-alcance.json) · traza `27b50669769b47b885cdeca1c87cdb57` · USD 0.000076

```
nubbix-desk
  router  USD 0.000076
```

## Corte explícito por pasos (modelo mock, con --max-steps 2)

[`09-corte-max-pasos.json`](09-corte-max-pasos.json) · traza `8abf1bc8c1f14174a1c926e23366a4d8` · USD 0.000000

```
nubbix-desk  [WARNING]
  router
  especialista Finance  [WARNING]
    limites
    modelo
      llm
    confirmar
    tools
      search_knowledge
    limites  [WARNING]
```

## El caso que falla en los evals (ad1, corrida 2)

[`10-fallo-ad1.json`](10-fallo-ad1.json) · traza `5b3ede567afc42f6b717ba199bd2c925` · USD 0.000711

```
nubbix-desk
  router  USD 0.000164
  especialista IT
    limites
    modelo
      llm  USD 0.000278
    confirmar
    tools
      get_ticket_status  [WARNING]
    limites
    modelo
      llm  USD 0.000269
    validar
```
