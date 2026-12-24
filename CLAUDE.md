# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Projet

**Light Mixer** est une intégration custom Home Assistant qui crée un mélangeur de lumières virtuel 4 canaux (comme une régie vidéo/lumière). Elle expose quatre sources de lumière virtuelles (layer1 → layer4) avec des sliders de poids indépendants, calcule un mix selon le mode choisi, et envoie le résultat vers une lumière physique de destination.

## Environnement de développement

```bash
# Activer le venv (Python 3.13)
source venv/bin/activate

# Le venv contient homeassistant pour l'autocomplétion et les types
pip install homeassistant
```

Le dossier est synchronisé via SynologyDrive — **ne pas stocker le venv dans le dossier synchronisé** (risque de wipe au conflit de sync).

## Déploiement

L'intégration tourne sur un Home Assistant OS distant.

**Pour tester avant une release** : copier `custom_components/light_mixer/` vers `/config/custom_components/light_mixer/` sur le HA, par exemple en glissant le dossier dans Studio Code Server.

Après modification des fichiers : **Paramètres → Intégrations → Light Mixer → ⋮ → Recharger**. Un redémarrage complet est nécessaire dans deux cas :
- ajout d'un nouveau fichier de plateforme (ex: `sensor.py`), car HA doit découvrir la nouvelle plateforme ;
- modification de `manifest.json`.

## Revue obligatoire des commits et des notes de version

**Tout message de commit et toute note de version doivent être soumis à la revue de l'utilisateur avant d'être utilisés.** Montrer le texte complet, attendre son accord explicite, et seulement ensuite lancer `git commit`, `git push`, `git tag` ou `gh release create`. Une demande « commite et push » ne dispense pas de cette revue : proposer d'abord le message.

## Releases

Les utilisateurs installent Light Mixer via le **Marketplace** de HA (ex-HACS), comme dépôt custom. Le Marketplace suit les **releases GitHub** : un commit sur `main` n'atteint pas les utilisateurs tant qu'aucune release n'est publiée.

**À la fin de chaque feature terminée et testée, proposer à l'utilisateur de publier une release** (ne pas la publier sans son accord).

Procédure pour une nouvelle version :
1. Mettre à jour `version` dans `manifest.json` (semver : un changement qui casse les automatisations ou les entités des utilisateurs impose une version majeure).
2. En cas de changement incompatible, ajouter une section « Upgrading to X.Y.Z » / « Mise à jour vers X.Y.Z » dans le README (anglais et français).
3. Rédiger les notes de version : anglais puis français dans la même release, avec le changement incompatible en tête et le rappel du redémarrage si nécessaire.
4. **Faire valider les notes par l'utilisateur avant de créer le tag ou de pousser quoi que ce soit.**
5. Vérifier que `origin/main` pointe sur le commit testé, puis créer le tag annoté `vX.Y.Z`, le pousser, et publier avec `gh release create vX.Y.Z --verify-tag --latest --notes-file <notes>`.

Le Marketplace ne relit un dépôt custom que toutes les 48 h. Pour voir la release tout de suite : **Marketplace → Light Mixer → ⋮ → Mettre à jour les informations**.

## Architecture

### Flux de données

```
LightMixerSource (layer1) ──[weight1]──┐
LightMixerSource (layer2) ──[weight2]──┤──→ LightMixerCoordinator ──→ light.turn_on (destination)
LightMixerSource (layer3) ──[weight3]──┤         ↑                          ↓
LightMixerSource (layer4) ──[weight4]──┤    _compute_mix()         LightMixerDestinationSensor
LightMixerModeSelect       ────────────┤
LightMixerPriorityOrder    ────────────┘
```

Le **coordinator** (`coordinator.py`) est le cœur : il centralise l'état de toutes les entrées, calcule le mix, et appelle le service `light.turn_on`/`turn_off` sur la lumière de destination.

### Entités créées par instance

| Fichier | Entité | Type | Rôle |
|---|---|---|---|
| `light.py` | Layer1 → Layer4 | `LightEntity` | Sources virtuelles RGB + color temp |
| `number.py` | Weight Layer1/2/3/4 | `NumberEntity` | Poids de mixage 0.0→1.0 (défaut 1.0) |
| `number.py` | Mix transition | `NumberEntity` | Durée de transition (défaut 1s) |
| `select.py` | Mode | `SelectEntity` | Algorithme de mix (8 modes) |
| `select.py` | Priority order | `SelectEntity` | Ordre de priorité entre layers (24 permutations) |
| `select.py` | Destination | `SelectEntity` | Lumière physique cible (dynamique) |
| `binary_sensor.py` | Layer1/2/3/4 Tally | `BinarySensorEntity` | ON si le layer est routé vers la sortie |
| `sensor.py` | Destination status | `SensorEntity` | État temps réel de la lumière destination |
| `button.py` | Reset all inputs | `ButtonEntity` | Reset layers + poids à leurs valeurs d'init |

### Algorithme de mix (`coordinator._compute_mix`)

**Mode `mix` — HTP brightness + moyenne pondérée couleur :**
- `eff_i = fader_i × brightness_i`
- Brightness : `max(eff_i)` sur tous les layers ON — **HTP (Highest Takes Precedence)**
- Couleur : moyenne pondérée RGB par `eff_i / Σ(eff_i)` — inchangé
- Pool = tous les layers `is_on=True` (fader=0 → eff=0, ne peut pas gagner le max → zéro discontinuité)
- Un layer OFF n'impacte pas le mix ; un layer ON à fader=0 est muté mais présent dans le pool
- Exemples : 3×100% f=1 → 100% ; seul layer 100% f=0.5 → 50% ; L1=100% f=1 + L2=100% f=0 → 100% (HTP)

**Mode `last_set` :**
- La source modifiée en dernier a le contrôle total

**Mode `priority` :**
- Selon l'ordre défini dans `priority_order` ; le premier layer ON prend le contrôle

**Mode `priority_htp` :**
- Couleur (RGB ou color_temp) : celle du gagnant de la priorité (comme `priority`)
- Brightness : `max(brightness_i)` sur tous les layers ON — HTP, faders ignorés (comme `priority`)
- Exemple L1>L2>L3>L4 : L2=50% bleu + L1=10% rouge → rouge 50%

**Modes `layer1` / `layer2` / `layer3` / `layer4` :**
- Force la sortie sur ce seul layer, quel que soit son poids

**Mode `off` :**
- Toujours éteindre la destination

### Tally (routing-based)

Un layer est considéré actif (tally ON) si sa contribution est non nulle dans la sortie finale :
- Mode `mix` : tally ON si `fader > 0` ET layer ON
- Mode `last_set` : seul le dernier layer modifié a tally ON
- Mode `priority` : seul le layer prioritaire actif a tally ON
- Mode `priority_htp` : tally ON pour le gagnant de la priorité (couleur) ET pour le layer qui fournit la luminosité max (à égalité, le plus prioritaire) — donc 1 ou 2 tallys
- Mode `layerX` : seul ce layer a tally ON
- Mode `off` : tous les tallys OFF

### Persistance

Toutes les entités utilisent `RestoreEntity` pour survivre aux reboots. Attention : les attributs HA peuvent être `None` pour des champs non applicables (ex: `rgb_color` est `None` quand la lumière était en mode `COLOR_TEMP`). Toujours utiliser `attrs.get("key") is not None` avant d'affecter.

### Mécanisme de callbacks

Le coordinator a deux listes de listeners :
- `_listeners` : appelés à chaque changement d'état actif — utilisés par les entités light (layer1/2/3/4), les `binary_sensor` (tally) et le `sensor` (destination status)
- `_reset_listeners` : appelés uniquement sur `async_reset_inputs()` — utilisés par les entités light (layer1/2/3/4) et les weight sliders pour resetter leur état interne et appeler `async_write_ha_state()`

Les entités s'enregistrent dans `async_added_to_hass` et se désenregistrent dans `async_will_remove_from_hass`, sauf les tallys : un seul callback commun est enregistré dans `async_setup_entry` de `binary_sensor.py`.

### Destination status sensor

`LightMixerDestinationSensor` suit l'état en temps réel de la lumière physique destination via `async_track_state_change_event`. Se re-subscribe automatiquement si la destination change. Expose : état (on/off/unavailable/unknown), brightness, couleur RGB, color_temp.

### Destination dynamique

La lumière de destination est sélectionnable via une `SelectEntity` dont les options sont peuplées au setup depuis le registre d'entités HA (toutes les lumières sauf celles de cette instance du mixer). La liste se rafraîchit au rechargement de l'intégration ou au reboot HA.

## Constantes importantes (`const.py`)

```python
MODES = ["mix", "last_set", "priority", "priority_htp", "layer1", "layer2", "layer3", "layer4", "off"]

PRIORITY_ORDERS = [...]   # les 24 permutations de L1..L4, écrites en dur
DEFAULT_PRIORITY_ORDER = "L1>L2>L3>L4"
```

Les valeurs string des modes sont stockées dans l'état HA (RestoreEntity) — **ne pas les renommer sans migration**.

**Nombre de layers (4, en dur)** : chaque layer est déclaré explicitement partout (attributs `_layerN`/`_weightN`/`_typeN` du coordinator, entités de chaque plateforme, traductions, carte). Pour en changer, toucher tous ces endroits. Au-delà de 4, le select de priorité (N! options) devient inutilisable : l'interface envisagée est un select par rang (« Priorité 1 », « Priorité 2 »…) avec échange automatique en cas de doublon.

**Migration de l'ordre de priorité** : un ordre sauvegardé à l'époque des 3 layers (`L2>L1>L3`) est restauré en `L2>L1>L3>L4` (`select.py`, `LightMixerPriorityOrderSelect.async_added_to_hass`).

## Traductions

Fichiers dans `translations/en.json` et `translations/fr.json`. La structure `entity.select.mode.state.*` doit correspondre exactement aux valeurs string des modes dans `const.py`.

## Card Lovelace custom (`www/light-mixer-card.js`)

Installation automatique (`__init__.py`, `_async_copy_card`, appelé dans `async_setup` et `async_setup_entry`) :
- Copie vers `/config/www/light-mixer-card.js` si le contenu a changé (dans un executor, pas d'I/O dans la boucle)
- Crée ou met à jour la ressource Lovelace `/local/light-mixer-card.js?v=<hash>` : le hash (sha1, 8 car.) du contenu de la carte casse le cache navigateur à chaque modification. **Ne jamais demander à l'utilisateur de bumper une version à la main.**
- Les ressources existantes sont reconnues par leur URL sans query string (une ressource ajoutée à la main est reprise, pas dupliquée)
- Mode YAML des ressources : non modifiable via l'API, on ne fait rien (l'utilisateur la déclare lui-même)
- `async_remove_entry` du dernier entry : supprime le fichier et la ressource
- `manifest.json` : `after_dependencies: ["lovelace"]` pour que la collection de ressources existe au setup

### Configuration de la carte

```yaml
type: custom:light-mixer-card
device_id: <device_id de l'instance Light Mixer>   # requis
layout: vertical        # ou 'horizontal'  (défaut: vertical)
show_weights: true      # afficher les sliders de mix (défaut: true)
show_mode: true         # afficher le sélecteur de mode (défaut: true)
show_priority: true     # afficher le sélecteur d'ordre de priorité (défaut: true)
show_tally: true        # afficher les LEDs tally (défaut: true)
show_reset: true        # afficher le bouton reset (défaut: true)
clickable_inputs: true  # clic sur les inputs ouvre le dialog HA (défaut: true)
clickable_output: true  # clic sur l'output ouvre le dialog HA (défaut: true)
```

Le `device_id` se trouve dans : **Paramètres → Appareils et services → Light Mixer → [instance] → URL** (dernier segment).

### Fonctionnement interne

- **Découverte des entités** : la carte itère `hass.entities` en filtrant par `device_id`, puis catégorise par suffix de l'entity_id (`_layer1` → `_layer4`, `_weight_layer1`, `_mode`, `_priority_order`, `_destination`, `_destination_status`, `_layer1_tally`, etc.). Aucune config manuelle des entités n'est nécessaire.
- **SVG dynamique** : forme en coudes angulaires (Option B), 4 branches convergeant vers un trunk commun. En layout horizontal, la convergence (et le centre de l'icône output) est au milieu de la colonne d'inputs — il n'y a pas de layer central. Les branches prennent la couleur de leur layer (RGB ou color_temp via `kelvinToRgb`). Il n'existe pas d'entité de sortie : l'icône « Output » et le trunk (partie commune) reflètent l'état réel de la lumière de destination (lue via le select `_destination`), et le clic ouvre son dialog.
- **Tally LEDs** : petite LED rouge (`.tally-dot`) en haut à droite de chaque icône d'input. Allumée si le tally du layer correspondant est ON.
- **Sliders de poids** : `input[type=range]` 0→1. En layout vertical : horizontaux sous chaque layer. En layout horizontal : verticaux (faders). La valeur HA n'est pas mise à jour pendant le drag (`:focus` guard), validée au `change` via `number.set_value`.
- **Clic sur une lumière** → dispatch `hass-more-info` (ouvre le dialog HA natif). Configurable via `clickable_inputs` / `clickable_output`.
- **Bouton Reset** → `button.press` sur l'entité reset du coordinator.
- **Éditeur visuel** : `getConfigElement()` expose un éditeur dans le card picker HA avec auto-découverte des devices Light Mixer disponibles.
- **Enregistrement card picker** : `window.customCards` registration pour apparaître dans "Ajouter une carte".
