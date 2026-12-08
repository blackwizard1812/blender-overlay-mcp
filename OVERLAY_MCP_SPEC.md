# Spécification Technique Consolidée : Passerelle MCP Overlay pour Blender

---

## 1. Architecture Générale et Responsabilités

Le système est découplé en trois couches indépendantes assurant un confinement de sécurité strict et une optimisation drastique des tokens pour les LLM clients (Claude, GPT, etc.).

```text
┌────────────────────────────────────────────────────────────────────────┐
│                        CLIENT LLM (Claude / GPT)                       │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ Protocole Standard MCP (STDIO / SSE)
                                    │ (5 outils sémantiques compacts)
┌───────────────────────────────────▼────────────────────────────────────┐
│                        SERVEUR OVERLAY MCP                             │
│  - Hôte du serveur MCP (FastMCP / Python 3.11+)                        │
│  - Validation Pydantic stricte des entrées du LLM                      │
│  - Contrôle de taille limite (2 Mo) avant émission réseau              │
│  - Orchestration transparente des tâches asynchrones (polling capture) │
│  - Formatage compact des réponses textuelles                           │
│  - Conversion des captures en blocs natifs MCP `ImageContent`          │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ Socket TCP Loopback (127.0.0.1:9876)
                                    │ Framing binaire [uint32 BE] + Payload JSON
                                    │ Authentification par jeton 256-bit éphémère (hmac)
┌───────────────────────────────────▼────────────────────────────────────┐
│                      ADDON BLENDER (HOST RUNTIME)                      │
│                                                                        │
│  ┌──────────────────────────────────────────────────────────────────┐  │
│  │ COUCHE TRANSPORT (overlay_transport.py)                          │  │
│  │  - Thread réseau dédié (indépendant de la boucle d'UI Blender)   │  │
│  │  - Limites asymétriques dès l'en-tête (2 Mo IN / 48 Mo OUT)      │  │
│  │  - Validation par hmac.compare_digest (zéro fuite dans les logs) │  │
│  └──────────────┬───────────────────────────────────▲───────────────┘  │
│                 │ Request Queue (Thread-Safe)       │ Response Queue   │
│  ┌──────────────▼───────────────────────────────────┴───────────────┐  │
│  │ COUCHE DISPATCHER & JOB MANAGER (overlay_dispatcher.py)          │  │
│  │  - Consommation sur thread principal via `bpy.app.timers`        │  │
│  │  - Verrou d'exécution unique partagé (opérations & hot-reload)   │  │
│  │  - Résolution dynamique des fonctions depuis les modules         │  │
│  │  - Machine à états des tâches asynchrones et jobs coopératifs    │  │
│  │  - Rechargement non-transactionnel (Hot-Reload) pragmatique      │  │
│  │  - ZÉRO fonction `exec()`, `eval()`, ou `execute_code`           │  │
│  └──────────────────────────────┬───────────────────────────────────┘  │
│                                 │ Invocation directe (Python in-memory)│
│  ┌──────────────────────────────▼───────────────────────────────────┐  │
│  │ BIBLIOTHÈQUE D'OPÉRATIONS (overlay_ops/)                         │  │
│  │  - Opérations métier isolées manipulant l'API `bpy`              │  │
│  │  - Imports modulaires stricts (pas d'import direct de fonctions) │  │
│  │  - Validation des préconditions avant mutation des datablocks    │  │
│  │  - Isolation complète : aucune dépendance réseau ou MCP          │  │
│  └──────────────────────────────────────────────────────────────────┘  │
└────────────────────────────────────────────────────────────────────────┘
```

### Principes Directeurs
1. **Élimination de la surface d'exécution arbitraire** : Le handler `execute_code`, les modules tiers (Meshy, Tripo, Polyhaven, Sketchfab) et tout appel à `eval()` ou `exec()` sont purgés de l'addon Blender.
2. **Absence de transmission de code** : Aucun fragment de code Python n'est généré par le LLM, ne transite sur le réseau, ni n'est exécuté dynamiquement dans Blender. Pas de sandbox AST.
3. **Étanchéité des threads** : Le thread réseau ne touche jamais à l'API `bpy`. Le thread Blender ne bloque jamais sur des E/S réseau.
4. **Opérations métier isolées** : Les opérations modifient l'état de Blender via `bpy` mais restent rigoureusement isolées de toute couche réseau, protocole ou MCP.

---

## 2. Arborescence des Fichiers

L'addon est conçu pour être indépendant de son nom de dossier d'installation via l'usage systématique de `__package__`.

```text
mcp-blender-overlay/
├── overlay_server/                    # Serveur MCP autonome (hors Blender)
│   ├── __init__.py
│   ├── config.py                      # Port 9876, secret d'authentification
│   ├── client_transport.py            # Client TCP (contrôle 2 Mo avant envoi, réception 48 Mo)
│   ├── schemas/                       # Schémas discriminés Pydantic avec contraintes de mode
│   │   ├── actions.py                 # Actions mesh, transform, material
│   │   └── inspect.py                 # Modes summary, objects, object_details, collections
│   └── server.py                      # 5 outils FastMCP (masquage de l'asynchronisme de capture)
│
├── <addon_folder>/                    # Package Addon Blender (nom réel dynamique)
│   ├── __init__.py                    # Enregistrement bpy, timers, hooks
│   ├── auth.py                        # Fichier secret 0600, hmac.compare_digest
│   ├── transport.py                   # Thread réseau, framing asymétrique strict
│   ├── dispatcher.py                  # Résolution dynamique et Hot-Reload sous verrou
│   ├── job_manager.py                 # Suivi d'état, contrats coopératifs, StopIteration.value
│   └── overlay_ops/                   # Opérations métier isolées (zéro réseau, pur bpy)
│       ├── __init__.py
│       ├── scene_ops.py               # Résumés compacts et requêtes filtrées
│       ├── mesh_ops.py                # Primitives et transformations isolées
│       ├── material_ops.py            # Shaders BSDF déclaratifs
│       └── render_ops.py              # Capture GPUOffScreen
```

---

## 3. Cadrage Réseau TCP (Asymétrie des Limites)

Pour des raisons de sécurité et d'efficacité mémoire, les limites de taille du protocole sont asymétriques et évaluées **dès la lecture de l'en-tête de longueur** côté réception, ainsi qu'**avant l'émission** côté client.

### 3.1 Définition des Seuils
- **Entrant vers Blender (Serveur MCP ➔ Addon)** : Limite stricte à **2 Mo** (`2 * 1024 * 1024` octets).
  - *Côté Serveur MCP* : Vérification préalable avant émission sur le socket (`if len(payload) > 2 * 1024 * 1024: raise PayloadTooLargeError(...)`).
  - *Côté Addon Blender* : Contrôle immédiat dès la lecture des 4 octets d'en-tête `uint32`.
- **Sortant de Blender (Addon ➔ Serveur MCP)** : Limite à **48 Mo** (`48 * 1024 * 1024` octets). Ce plafond absorbe une image PNG brute de 32 Mo encodée en Base64 (`~42,67 Mo`) plus l'enveloppe JSON.

```text
 0                   1                   2                   3
 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|               Frame Length (uint32 Big-Endian)                |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|                                                               |
|                   JSON Payload (UTF-8 bytes)                  |
|                                                               |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
```

### 3.2 Contrôle Côté Addon (Sens Entrant)
```python
# Validation immédiate à la lecture des 4 octets d'en-tête
if frame_length > 2 * 1024 * 1024:
    client_sock.close()
    raise ValueError(f"Incoming frame length {frame_length} exceeds 2 MB limit. Connection dropped.")
```

---

## 4. Concurrence et Résolution des Courses (State Machine `RequestFuture`)

Pour éliminer la fenêtre de course où une requête expirerait pendant l'attente du verrou, **l'acquisition du verrou d'exécution précède impérativement la vérification de l'état `try_begin_execution()`**.

### 4.1 États d'une Requête Synchrone
```text
[QUEUED] ──(Timeout réseau avant exécution)──────> [TIMED_OUT] (Ne démarrera jamais)
   │
   ├──(Client déconnecté avant exécution)────────> [CANCELLED] (Ne démarrera jamais)
   │
   ▼ (Verrou acquis + vérification réussie)
[RUNNING] ──(Opération achevée)───────────────────> [COMPLETED] (Réponse renvoyée)
   │
   └──(Timeout ou déconnexion pendant exécution)──> [ABANDONED] (Opération finit, résultat ignoré)
```

### 4.2 Règles du Contrat de Concurrence
1. **Requêtes `TIMED_OUT` ou `CANCELLED`** : Elles ne démarrent **jamais**. Aucun datablock n'est altéré.
2. **Requêtes `ABANDONED`** : Si le timeout réseau survient alors que l'opération a déjà démarré (`RUNNING`), l'opération monolithique Blender continue son cours jusqu'à la fin de son exécution normale, mais son résultat est détruit et n'est plus émis sur le réseau.
3. **Déconnexion TCP** : Une coupure réseau n'est pas une garantie d'annulation si l'opération est déjà entrée en phase `RUNNING`.

### 4.3 Boucle Consommatrice Blender Sécurisée (`bpy.app.timers`)
```python
def _drain_queue_timer():
    """Consommateur sur le thread principal Blender."""
    while not request_queue.empty():
        try:
            future = request_queue.get_nowait()
        except queue.Empty:
            break

        # ACQUISITION DU VERROU AVANT DE VALIDER LE DÉPART :
        # Empêche toute transition vers TIMED_OUT/ABANDONED pendant l'attente du verrou.
        with dispatcher._execution_lock:
            if not future.try_begin_execution():
                # La requête a déjà été marquée TIMED_OUT ou CANCELLED par le thread réseau
                continue

            try:
                response = dispatcher.dispatch(future.data)
                future.finish_execution(response)
            except Exception as e:
                logger.error(f"Execution error: {e}", exc_info=True)
                future.finish_execution({"status": "ERROR", "error": {"message": str(e)}})

    # Retourner un float continue le timer. Retourner None arrête le timer.
    return 0.05
```

---

## 5. Hot-Reload Réaliste et Cohérence des Dépendances Internes

Le Hot-Reload est non-transactionnel et verrouillé. Pour garantir la cohérence des appels après rechargement, **les modules d'opérations s'importent mutuellement sous forme de modules (`from . import mesh_ops`), et jamais par symboles directs (`from .mesh_ops import func`)**.

1. **Règle d'Import Interne** :
   ```python
   # STRICTEMENT INTERDIT dans overlay_ops :
   # from .mesh_ops import create_primitive  (Conserverait une référence morte post-reload)

   # OBLIGATOIRE :
   from . import mesh_ops
   mesh_ops.create_primitive(...)
   ```
2. **Verrou Partagé Unique** : Le rechargement acquiert `dispatcher._execution_lock` de manière non-bloquante. Si une opération tourne, le rechargement est refusé immédiatement.
3. **Résolution Dynamique des Handlers** : Le dispatcher stocke `("scene_ops", "inspect_scene")` et résout dynamiquement la fonction depuis `sys.modules` à chaque exécution.
4. **Identification du Package** : Utilisation stricte de `__package__`. Aucun fallback en dur. Si `__package__` est vide, échec immédiat.

```python
def execute_system_reload(self) -> dict:
    if not __package__:
        return {"status": "ERROR", "message": "Cannot determine __package__ for hot-reload."}

    if not self._execution_lock.acquire(blocking=False):
        return {"status": "ERROR", "message": "Cannot reload while an operation is running."}

    # Ordre de rechargement respectant l'arborescence réelle
    modules = [
        f"{__package__}.overlay_ops.scene_ops",
        f"{__package__}.overlay_ops.mesh_ops",
        f"{__package__}.overlay_ops.material_ops",
        f"{__package__}.overlay_ops.render_ops",
    ]

    try:
        for mod_name in modules:
            if mod_name in sys.modules:
                importlib.reload(sys.modules[mod_name])
            else:
                importlib.import_module(mod_name)
        return {"status": "SUCCESS"}
    except Exception as e:
        logger.critical(f"Hot-reload failed: {e}", exc_info=True)
        return {
            "status": "ERROR",
            "message": f"Reload failed mid-process: {str(e)}. System is in an inconsistent state."
        }
    finally:
        self._execution_lock.release()
```

---

## 6. Jobs Asynchrones et Contrat Coopératif

Le `JobManager` gère le cycle de vie des tâches asynchrones. **Une opération monolithique Blender reste bloquante pour l'interface même lorsqu'elle est déclarée comme Job.**

### 6.1 Cycle de Vie et États des Jobs
- `QUEUED` : Tâche enregistrée en attente de prise en charge.
- `RUNNING` : Tâche en cours d'exécution.
- `CANCELLING` : Annulation demandée par le client, nettoyage interne coopératif en cours.
- `CANCELLED` : Tâche interrompue proprement avant ou pendant son cycle coopératif.
- `COMPLETED` : Tâche terminée avec succès, résultat final disponible.
- `FAILED` : Tâche interrompue par une exception non gérée.
- `EXPIRED` : TTL de conservation du résultat dépassé (purge mémoire).

### 6.2 Contrat du Générateur Coopératif et Récupération du Résultat
Pour les opérations découpables (ex: instanciation en masse), la fonction métier est un générateur Python :
```python
def procedural_generation_job(job_context, params):
    try:
        total_steps = params.get("count", 100)
        for i in range(total_steps):
            if job_context.is_cancelled():
                # Annulation coopérative : nettoyage et sortie
                return {"cancelled": True, "created": i}

            # Travail atomique du tick
            # ... instanciation d'un lot ...

            yield (i + 1) / total_steps  # Progression flottante 0.0 -> 1.0

        # RÉSULTAT FINAL : retourné via StopIteration.value
        return {"created": total_steps, "status": "ALL_INSTANCES_GENERATED"}

    finally:
        # Nettoyage garanti en cas d'erreur ou d'abandon
        pass
```

Le `JobManager` consomme le générateur à chaque tick du timer :
```python
try:
    progress = next(job.generator)
    job.progress = progress
except StopIteration as e:
    # Récupération explicite de la valeur de retour finale
    job.result = e.value
    job.status = JobStatus.CANCELLED if job.is_cancelled() else JobStatus.COMPLETED
except Exception as e:
    job.error = str(e)
    job.status = JobStatus.FAILED
```

> **Règle impérative sur l'annulation :** L'action `job.cancel` positionne le flag d'annulation du job. Elle ne peut en aucun cas interrompre une opération monolithique non coopérative déjà engagée dans un calcul C de `bpy`.

---

## 7. Outils MCP Exposés et Orchestration de la Capture

Le serveur MCP expose **exclusivement 5 outils sémantiques**.

### 7.1 Masquage de l'Asynchronisme pour `blender_capture_preview`
Pour le LLM, la capture d'image se comporte comme un outil synchrone standard qui renvoie directement l'image. Le serveur MCP gère l'asynchronisme de façon totalement transparente :
1. Le LLM appelle `blender_capture_preview`.
2. Le serveur MCP envoie `CALL_ASYNC` (`render.capture_preview`) à l'addon Blender.
3. L'addon répond immédiatement `{"status": "ACCEPTED", "job_id": "job_xyz"}`.
4. Le serveur MCP boucle en local (`CALL` `job.get_status`) à intervalle régulier (ex: 50 ms) avec un timeout global (ex: 10 s).
5. Dès que l'état passe à `COMPLETED`, le serveur MCP extrait `image_base64`.
6. Le serveur MCP effectue `base64.b64decode()`.
7. Le serveur MCP retourne au client LLM un bloc natif `ImageContent(type="image", data=bytes, mimeType="image/png")`.

### 7.2 Catalogue des 5 Outils MCP et Contraintes Pydantic

| Outil MCP | Action Interne | Paramètres et Contraintes Pydantic | Description |
| :--- | :--- | :--- | :--- |
| **`blender_inspect_scene`** | `scene.inspect` | - `mode`: `"summary"` \| `"objects"` \| `"object_details"` \| `"collections"`<br>- `object_name`: requis si `mode="object_details"`, interdit sinon.<br>- `type_filter`: optionnel, uniquement valide si `mode="objects"`.<br>- `collection_name`: optionnel, filtre de collection.<br>- `limit` (1..100) & `offset` (>=0): applicables uniquement pour `"objects"` et `"collections"`. | Diagnostic textuel de scène ultra-optimisé avec validation croisée des filtres. |
| **`blender_execute_action`** | Dépend de l'action (`mesh.create_primitive`, etc.) | Union discriminée Pydantic stricte par champ `action`. Chaque sous-action définit ses types (`location: tuple[float,float,float]`, `scale`, etc.). | Exécution de modifications déterministes. Zéro code arbitraire. |
| **`blender_get_task_status`** | `job.get_status` | `job_id`: `str`. | Interroge l'avancement d'un job (`QUEUED`, `RUNNING`, `CANCELLING`, `CANCELLED`, `COMPLETED`, `FAILED`). |
| **`blender_cancel_task`** | `job.cancel` | `job_id`: `str`. | Demande l'annulation coopérative d'un job asynchrone en cours. |
| **`blender_capture_preview`** | `render.capture_preview` | - `resolution`: `tuple[int, int]` (max 1024x1024)<br>- `shading_type`: `"WIREFRAME"` \| `"SOLID"` \| `"MATERIAL"` \| `"RENDERED"` | Capture GPUOffScreen transmise au LLM sous forme d'image native MCP (polling masqué). |

---

## 8. Enveloppes de Messages Wire (TCP)

**Requête standard synchrone :**
```json
{
  "protocol": "blend-overlay/v1",
  "id": "req_sync_001",
  "token": "<GENERATED_256_BIT_SECRET>",
  "type": "CALL",
  "action": "scene.inspect",
  "params": {"mode": "summary"}
}
```

**Lancement Asynchrone de Capture :**
```json
{
  "protocol": "blend-overlay/v1",
  "id": "req_async_002",
  "token": "<GENERATED_256_BIT_SECRET>",
  "type": "CALL_ASYNC",
  "action": "render.capture_preview",
  "params": {"resolution": [512, 512], "shading_type": "SOLID"}
}
```

**Polling de Job (Addon ➔ Serveur MCP une fois complété) :**
```json
{
  "id": "req_poll_003",
  "status": "SUCCESS",
  "result": {
    "job_status": "COMPLETED",
    "data": {
      "mime_type": "image/png",
      "resolution": [512, 512],
      "image_base64": "iVBORw0KGgoAAAANSUhEUgAA..."
    }
  }
}
```

**Annulation de Job :**
```json
{
  "protocol": "blend-overlay/v1",
  "id": "req_cancel_004",
  "token": "<GENERATED_256_BIT_SECRET>",
  "type": "CALL",
  "action": "job.cancel",
  "params": {"job_id": "job_01JAX99R"}
}
```

---

## 9. Sécurité, Authentification et Points de Validation

1. **Authentification Sécurisée (`hmac.compare_digest`)** :
   - La vérification du jeton utilise exclusivement `hmac.compare_digest(received_token, expected_token)` pour immuniser le canal contre les attaques par canal auxiliaire (timing attacks).
   - Les jetons sont exclus de toute chaîne de formatage de logs.
2. **APIs Dépendantes de la Version Blender (Points à tester empiriquement)** :
   - `gpu.types.GPUOffScreen` et `offscreen.texture_color.read()` (syntaxe et disponibilité des contextes GPU sous Blender 4.x+).
   - `bpy.context.temp_override(area=area, region=region)` pour l'évaluation correcte des espaces 3D.
   - Présence et bon fonctionnement de `numpy` dans l'interpréteur Python embarqué de Blender.
3. **Transmission Binaire MCP** :
   - Le serveur MCP décode systématiquement la chaîne Base64 en `bytes` avant de peupler l'attribut `data` d'`ImageContent`.
