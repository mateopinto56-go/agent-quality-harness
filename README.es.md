[English](README.md) | Español

# agent-quality-harness

Falla cuando un agente de programación cambia archivos que no son de su tarea, se salta las pruebas o no tiene la aprobación de otra persona.

![Terminal: agent-harness gate falla por tres motivos: un archivo fuera de lo permitido, una prueba sin correr y ninguna aprobación. Se corrigen los tres y pasa.](docs/demo.gif)

En la grabación, un cambio de `ana` toca `deploy.yml`, que su contrato no permite. Pasa cuando ese archivo vuelve a estar como antes, las pruebas han pasado con esa versión y otra persona la ha aprobado.

Escribes un archivo JSON, el **contrato**, con los archivos que puede tocar una tarea y los comandos que tienen que salir bien. `agent-harness gate` sale con 0 solo si:

1. todo archivo cambiado desde `--base` encaja en los patrones permitidos (**auditoría de alcance**; sin `--base`, o si no hay cambios desde ella, el gate sale con 2);
2. cada comando salió bien y los archivos no han cambiado desde que terminó (**recibos**; el carril `docs` no los pide, y no se nota una edición hecha mientras el comando corre);
3. un revisor con un nombre distinto al del proceso aprobó esta versión exacta y el último voto de ningún revisor es un rechazo (**revisión**; el carril `infra` pide dos aprobaciones).

Un **carril** es el tipo de tarea: `docs`, `code` o `infra` por defecto. Los nombres de los revisores se declaran, no se verifican. Solo biblioteca estándar de Python.

Cualquier commit nuevo invalida los recibos y aprobaciones anteriores: mira [lo que anula una aprobación](#lo-que-anula-una-aprobación).

## Instalación

```sh
git clone https://github.com/mateopinto56-go/agent-quality-harness.git && cd agent-quality-harness && chmod +x bin/agent-harness
```

Python 3.8+ y git. Solo biblioteca estándar.

## Ejemplo

```sh
bin/agent-harness validate examples/contract.example.json
mkdir -p .harness && cp examples/contract.example.json .harness/contract.json
bin/agent-harness scope   .harness/contract.json --base main
bin/agent-harness receipt .harness/contract.json
bin/agent-harness review  .harness/contract.json --reviewer reviewer-b --verdict approve
bin/agent-harness gate    .harness/contract.json --base main --lanes examples/lanes.example.json
```

Ejecútalo en una rama con tus cambios: en un clon recién hecho no hay nada que revisar, y `scope` y `gate` salen con 2. El contrato va en `.harness/` para que la auditoría de alcance no lo cuente como un cambio. El estado se guarda en `.harness/`, dentro del repositorio que se revisa. El arnés deja esa carpeta fuera de sus comprobaciones, pero solo el `.gitignore` de este repositorio la incluye: añádela al tuyo.

## Lo que anula una aprobación

- Cualquier commit nuevo invalida los recibos y aprobaciones anteriores.
- Cualquier cambio en el contrato invalida las aprobaciones anteriores, también las que registraron versiones que no guardaban el contrato, pero no retira un rechazo, salvo que cambie el nombre de la tarea.
- Un commit nuevo o una edición sin commit sí retiran un rechazo, y entonces hacen falta aprobaciones nuevas.

## Límites y modelo de confianza

- Es una **comprobación de proceso, no una frontera de seguridad.** La identidad del revisor es **declarada** (el nombre de `--reviewer` es lo que pase quien llama); nada la autentica.
- `.harness/` guarda recibos y veredictos como JSON simple. **Cualquiera con permiso de escritura puede editarlo.** Para más garantías, déjalo fuera del alcance del proceso que trabaja (otro usuario, montaje de solo lectura).
- La carpeta es siempre `.harness/` en la raíz del repositorio y el arnés no comprueba firmas: si firmas los archivos, verifícalos tú antes de la puerta.
- Las revisiones que se registran a la vez se esperan una a otra; en Windows, o en un disco sin bloqueo de archivos, `review` avisa de que no puede esperar: regístralas ahí de una en una.
- Si una revisión se corta mientras se registra, los veredictos anteriores siguen en el archivo; cuando no pudo limpiar lo suyo, porque la mataron, la puerta puede salir con 2 hasta que se registre otra revisión, y el veredicto cortado no cuenta. Si era la primera revisión de la tarea, el archivo puede quedar vacío: bórralo y registra la revisión otra vez.
- Los criterios se **ejecutan con `shell=True`** desde el contrato. Ejecuta solo contratos de confianza y nunca construyas un contrato con datos no confiables.
- `scope` y `gate` necesitan `--base`, el commit del que partió el trabajo o la rama de la que salió; sin él salen con 2.
- Si trabajas en la propia rama principal, pasa el commit del que partiste, no el nombre de la rama: una rama comparada consigo misma no tiene cambios confirmados, así que salen con 2 o, si hay ediciones sin confirmar, miran solo esas ediciones y lo dicen.
- Las versiones anteriores usaban `HEAD~1`, que solo mira el último commit y los cambios sin confirmar, así que el gate podía aprobar un archivo prohibido de un commit anterior.
- Si el trabajo es un solo commit, pasa `--base HEAD~1`.
- La auditoría compara el resultado, no cada commit: un archivo añadido y quitado dentro del mismo trabajo no se informa, aunque sigue en el historial.
- La auditoría de alcance cubre los cambios confirmados desde el punto en que la rama se separó de `--base` (los archivos que solo cambió `--base` después quedan fuera), los cambios sin preparar y preparados, y los archivos sin seguimiento (no los ignorados).
- En los patrones permitidos `*` también incluye `/`, así que `src/*` cubre todas las subcarpetas de `src`; `**/` exige al menos una carpeta, así que `src/**/*.py` deja fuera `src/b.py` y `src/*.py` cubre los dos.
- `app/[id]/*` cubre la carpeta `[id]`, pero también `i` y `d`, porque los corchetes son un conjunto de caracteres; `app/[[]id]/*` cubre solo `[id]`.
- Los archivos nuevos sin seguimiento dentro de un submódulo no se informan.
- En un **clon poco profundo**, o sin antepasado común, la auditoría compara con el propio `--base`, así que también informa de los archivos que solo cambió `--base`; en un clon poco profundo, `git fetch --unshallow` lo evita. Los commits que ya están en el historial de `--base` no se auditan otra vez, aunque `--base` los revirtiera después. Unir otra vez la rama no los trae de vuelta; para auditarlos, pasa como `--base` el punto de separación original.
- Un recibo o una aprobación se **invalida con un commit nuevo o con una edición sin commit**, esté o no en el índice, en archivos con o sin seguimiento, también dentro de submódulos y repositorios anidados (no se miran los ignorados, los marcados `assume-unchanged` o `skip-worktree`, lo que solo está en el índice de un submódulo o repositorio anidado, ni las ediciones que el propio Git no informa como cambio, como las que esconde un filtro clean, la conversión de finales de línea o `core.fileMode=false`): el arnés guarda el commit y una huella del árbol de trabajo y del índice y compara ambos en la puerta.

## Pruebas

```sh
bash tests/run.sh
```

## Licencia

MIT, ver [LICENSE](LICENSE).

---

¿Lo quieres montado en tu equipo o negocio? → [Lo instalamos por ti](https://github.com/mateopinto56-go/agent-ops-toolkit/blob/main/docs/lo-instalamos.md?utm_source=github&utm_medium=readme&utm_campaign=agent-quality-harness)
