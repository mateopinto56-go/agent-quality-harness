[English](README.md) | Español

# agent-quality-harness

Una puerta de calidad pequeña y sin dependencias para el trabajo de procesos automáticos de programación. Un trabajo no cuenta como terminado hasta que tiene:

1. un **contrato** (tarea, carril, ejecutor, patrones de archivos permitidos, criterios como comandos de shell);
2. una **auditoría de alcance** limpia (ningún archivo cambiado fuera de lo permitido);
3. **recibos** (cada criterio se ejecutó en el commit actual: se guardan el código de salida y el hash de la salida);
4. **revisión independiente** (un revisor distinto del ejecutor aprobó *este* commit);
5. una **puerta por carril** (los carriles más estrictos, como `infra`, piden más aprobaciones).

Cualquier commit nuevo invalida los recibos y aprobaciones anteriores.

## Instalación

```sh
git clone <este repositorio> && cd agent-quality-harness && chmod +x bin/agent-harness
```

Python 3.8+ y git. Solo biblioteca estándar.

## Ejemplo

```sh
bin/agent-harness validate examples/contract.example.json
# el contrato va en .harness/ para que la auditoría de alcance no lo cuente como un cambio
mkdir -p .harness && cp examples/contract.example.json .harness/contract.json
bin/agent-harness scope   .harness/contract.json --base main
bin/agent-harness receipt .harness/contract.json
bin/agent-harness review  .harness/contract.json --reviewer reviewer-b --verdict approve
bin/agent-harness gate    .harness/contract.json --base main --lanes examples/lanes.example.json
```

El estado se guarda en `.harness/` (ignorado por git) dentro del repositorio.

## Límites y modelo de confianza

- Es una **comprobación de proceso, no una frontera de seguridad.** La identidad del revisor es **declarada** (el nombre de `--reviewer` es lo que pase quien llama); nada la autentica.
- `.harness/` guarda recibos y veredictos como JSON simple. **Cualquiera con permiso de escritura puede editarlo.** Para más garantías, déjalo fuera del alcance del proceso que trabaja (otro usuario, montaje de solo lectura) o firma los archivos.
- Los criterios se **ejecutan con `shell=True`** desde el contrato. Ejecuta solo contratos de confianza y nunca construyas un contrato con datos no confiables.
- La auditoría de alcance cubre los cambios confirmados desde `--base`, los cambios sin preparar y preparados, y los archivos sin seguimiento (no los ignorados).
- Un recibo o una aprobación se **invalida con cualquier cambio**, también con ediciones **sin commit**: el arnés guarda el commit y una huella del árbol de trabajo y compara ambos en la puerta.

## Pruebas

```sh
bash tests/run.sh
```

## Licencia

MIT, ver [LICENSE](LICENSE).

---

¿Lo quieres montado en tu equipo o negocio? → [Lo instalamos por ti](https://github.com/mateopinto56-go/agent-ops-toolkit/blob/main/docs/lo-instalamos.md?utm_source=github&utm_medium=readme&utm_campaign=agent-quality-harness)
