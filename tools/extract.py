#!/usr/bin/env python3
"""Dawn of War IV: every number the simulator needs, read from the asset bundles of your own copy of the game.

  python tools/extract.py        writes private/sim_data.json (needs UnityPy and objdump; the game is not started)

Where it looks, all by environment variable:
  DOW4_ASSETS  folder with src/Base/ (the game's bundles) and index.jsonl (one line per bundle: bundle, size, cabs, containers)
  DOW4_CPP2IL  output of Cpp2IL for the game: out-diffable-cs/DiffableCs/ and game/GameAssembly.dll
  DOW4_CARDS   unitcards.json as the arena mode of dow4-factions writes it (default private/unitcards.json)
  DOW4_EXTRA   optional folder: avoidance.json, reactions.json (knock-down thresholds per model); defaults are used without it
Written for build 27447005 (Patch 2); another build moves the addresses in config().
Steps: 1 dump the ScriptableObjects of the needed bundles into pickles (cache folder)  2 walk from the units to
everything they reference  3 write each object with the field names of its *SimulationData class, skirmish values applied
the way SkirmishOverrides.Evaluate does.
"""
import collections, glob, json, math, os, pickle, re, struct, subprocess, sys
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
PRIVATE = os.path.join(os.path.dirname(HERE), 'private')
ASSETS = os.path.join(os.environ.get('DOW4_ASSETS', PRIVATE + '/assets'), '')
BUNDLES = ASSETS + 'src/Base/'
CPP = os.path.join(os.environ.get('DOW4_CPP2IL', PRIVATE + '/cpp2il'), '')
CS = CPP + 'out-diffable-cs/DiffableCs/'
DLL = CPP + 'game/GameAssembly.dll'
CARDS = os.environ.get('DOW4_CARDS', PRIVATE + '/unitcards.json')
EXTRA = os.environ.get('DOW4_EXTRA', PRIVATE)
CACHE = os.environ.get('SIMDATA_CACHE') or os.path.join(os.environ.get('TMPDIR', '/tmp'), 'dow4-so') + '/'
TICK = 16  # GameConfiguration.TickRate


# ---------------------------------------------------------------- 1. bundles -> ScriptableObjects
def dump_bundle(b):
    out = CACHE + b + '.pkl'
    if os.path.exists(out):
        return b, ''
    import UnityPy
    UnityPy.config.FALLBACK_UNITY_VERSION = '6000.3.23f1'
    env = UnityPy.load(BUNDLES + b)
    objs, scripts, err = {}, {}, ''
    for o in env.objects:
        f = o.assets_file
        cab = f.name.lower()
        if o.type.name == 'MonoScript':
            scripts[(cab, o.path_id)] = o.read_typetree()['m_ClassName']
        elif o.type.name == 'MonoBehaviour':
            if struct.unpack_from('<iq', o.get_raw_data()) != (0, 0):
                continue  # component of a GameObject, not a data asset
            try:
                objs[(cab, o.path_id)] = (o.read_typetree(), [x.path.split('/')[-1].lower() for x in f.externals])
            except Exception as x:
                err += f'{b} {o.path_id} {x}; '
    pickle.dump((objs, scripts), open(out, 'wb'))
    return b, err


class Store:
    def __init__(self):
        os.makedirs(CACHE, exist_ok=True)
        recs = [json.loads(l) for l in open(ASSETS + 'index.jsonl')]
        self.cab = {c: r for r in recs for c in r.get('cabs', [])}
        self.A, self.S, self.loaded = {}, {}, set()
        script_cab = 'cab-8e1919263e32f7182fedd1b23b9e2867'
        self.load([r['bundle'] for r in recs if any(c.startswith('Assets/Configs/') for c in r.get('containers', []))]
                  + [self.cab[script_cab]['bundle']])
        # models, vehicles, structures and visual weapons live next to the art: follow the references into them
        follow = {('UnitData', 'Model'), ('UnitData', 'Vehicle'), ('WeaponSharedData', 'VisualWeapon'), ('UpgradeData', None)}
        for _ in range(4):
            need = set()
            for k in list(self.A):
                c = self.cls(k)
                if c not in ('UnitData', 'WeaponSharedData', 'UpgradeData', 'ModelData', 'VehicleData'):
                    continue
                for name, p in walk(self.A[k][0]):
                    if (c, name) in follow or (c == 'UpgradeData' and 'odel' in name + 'x' or name in ('Vehicle', 'VehicleData')) \
                            or name in ('WeaponSharedData', 'BuffSet', 'DeathExplosionData', 'DeathExplosion'):
                        r = self.ref(k, p)
                        if r and r not in self.A and r[0] in self.cab and self.cab[r[0]]['size'] < 3e8:
                            need.add(self.cab[r[0]]['bundle'])
            need -= self.loaded
            if not need:
                break
            self.load(sorted(need))
        self.ids = {}
        for k, (t, _) in self.A.items():
            if t.get('_identifier'):
                self.ids.setdefault((self.cls(k), t['_identifier']), k)

    def load(self, bundles):
        with Pool(3, maxtasksperchild=6) as p:
            for b, err in p.imap_unordered(dump_bundle, bundles):
                if err:
                    print('WARN', err)
        for b in bundles:
            o, s = pickle.load(open(CACHE + b + '.pkl', 'rb'))
            self.A.update(o)
            self.S.update(s)
            self.loaded.add(b)

    def ref(self, k, p):
        if not p or p['m_PathID'] == 0:
            return None
        return (k[0] if p['m_FileID'] == 0 else self.A[k][1][p['m_FileID'] - 1], p['m_PathID'])

    def cls(self, k):
        return self.S.get(self.ref(k, self.A[k][0]['m_Script']), '?') if k in self.A else '?'

    def name(self, k):
        t = self.A[k][0]
        return t.get('_identifier') or t.get('m_Name')


def walk(o, name=''):
    if isinstance(o, dict):
        if set(o) == {'m_FileID', 'm_PathID'}:
            yield name, o
        else:
            for a, b in o.items():
                if a not in ('m_Script', 'm_GameObject'):
                    yield from walk(b, a)
    elif isinstance(o, (list, tuple)):
        for b in o:
            yield from walk(b, name)


# ---------------------------------------------------------------- 2. class dump: enums, field types, override keys
class Classes:
    def __init__(self):
        self.enums, self.fields, self.over = {}, collections.defaultdict(dict), collections.defaultdict(dict)
        pat = re.compile(r'^\s*(?:public|private|protected|internal)[\w ]*? (?:class|struct|enum|interface) ([\w`<>]+)(?: : ([\w.<>`, ]+))?')
        self.base = {}
        # several enums/classes share a short name: the battle library's wins, then the shared config, then the rest
        rank = ['KingArt.BattleLib.Public/', 'KingArt.GameConfig', 'Dow4.Data', 'Dow4.', 'KingArt', 'Assembly-CSharp']
        order = lambda f: next(i for i, r in enumerate(rank) if ('/DiffableCs/' + r) in f)
        files = [f for f in glob.glob(CS + '**/*.cs', recursive=True) if re.search(r'/DiffableCs/(KingArt|Dow4|Assembly-CSharp)', f)]
        for f in sorted(files, key=lambda f: (order(f), f)):
            skip = 'PowernodeShapeEnum' in f or 'SpatialSystem.cs' in f  # their ShapeType is another one
            if skip:
                continue
            mine = set()
            stack, key, depth = [], None, 0
            for l in open(f, encoding='utf-8', errors='replace'):
                m = pat.match(l)
                if m:
                    stack = stack[:len(l) - len(l.lstrip('\t'))] + [m[1]]
                    if ' enum ' in l and m[1] not in self.enums:
                        self.enums[m[1]] = {}
                        mine.add(m[1])
                    elif m[2]:
                        self.base.setdefault(m[1], m[2].split(',')[0].split('<')[0].strip())
                    is_enum = ' enum ' in l
                    continue
                if not stack:
                    continue
                m = re.match(r'(\t*)(\w+) = (-?\d+),', l)
                if m and is_enum:
                    if stack[-1] not in mine:
                        continue
                    self.enums[stack[-1]].setdefault(int(m[3]), m[2])
                    continue
                m = re.search(r'HasSkirmishOverride\(SkirmishOverrideType::(\w+) \(\d\), "(\w+)"', l)
                if m:
                    key = m[2]
                m = re.match(r'(\t*)(?:public|private|protected|internal) (?!static|const)(?:readonly )?([\w<>,\[\]` .]+?) (<?\w+>?\w*); //Field offset', l)
                if m:
                    c = stack[min(len(m[1]) - 1, len(stack) - 1)]
                    self.fields[c].setdefault(m[3], m[2])
                    if key:
                        self.over[c].setdefault(m[3], key)
                        key = None

    def lookup(self, table, c, name):
        for _ in range(8):
            if c in table and name in table[c]:
                return table[c][name]
            c = self.base.get(c)
            if not c:
                return None
        return None


FLAGS = {'WeaponExtensionType', 'WeaponUsageFlags', 'CombatState', 'CombatInteractionType', 'ScenarioModes', 'CombatStyle', 'WeaponType'}


def enum_name(C, e, v):
    t = C.enums[e]
    if v in t:
        return t[v]
    if v == -1:
        return 'All'
    if v > 0:
        parts = [(b, n) for b, n in sorted(t.items()) if b > 0 and b & (b - 1) == 0 and v & b]
        rest = v - sum(b for b, _ in parts)  # bits without a name (old values left in assets) stay as a number
        if parts:
            return '|'.join([n for _, n in parts] + ([str(rest)] if rest else []))
    return v


# presentation only: never written
DROP = re.compile(r'Icon|Sfx|SFX|Audio|Shout|LocaKey|LocaOverride|ToolTip|Tooltip|Cursor|Portrait|EditorDisplayName|^DisplayInToolTip$|'
                  r'ArmyPainter|LastStandPreview|SelectionCircle|Corpse|Fragments|^Puppet|PuppetPrefab|PreviewPrefab|VfxAssign|VFX|'
                  r'^Animations$|^Bones$|AnimationClip|ConditionalAnimation|^Id$|^_unusedField$|^m_|^references$|^<Icon|^<Alternative|^<Overhead|'
                  r'AnimCtrl|EffectBones|AimBone|AnimatorBone|SubMesh|StatusEffects$|Hovered|CombatDirectorConfig|CodiConfig|CommandGrid|'
                  r'VisualPuppet|^VisualWeapon|SecondaryMelee|ImpactEffect|ImpactPoints|CameraShake|IndicatorType|^GroundIndicator|HasSpecial|'
                  r'^IsWIP|ImageIcon|DisplayFolder|DisplayName|VisualBalancing|UIBalancing|Shuriken|Decal|BlobShadow')


class Writer:
    def __init__(self, store, C):
        self.s, self.C, self.queue, self.missing = store, C, [], collections.Counter()
        self.weapon_lists = False

    # overrides: only non-empty entries, "Type|KEY|value"
    def overrides(self, o):
        res = {}
        for e in (o or {}).get('_serializedOverrideEntries', []):
            if not e:
                continue
            typ, key, val = e.split('|', 2)
            if typ == 'Float':
                res[key] = float(val.replace(',', '.'))
            elif typ == 'Int':
                res[key] = int(val)
            else:
                res[key] = val
        return res

    def num(self, v):
        if isinstance(v, float):
            if v != v or v in (math.inf, -math.inf):
                return None
            r = float('%.7g' % v)  # float32 -> shortest decimal
            return int(r) if r == int(r) and abs(r) < 1e15 else r
        return v

    def target(self, k, where=''):
        """a reference: queue the object and return its id"""
        if k is None:
            return None
        if k not in self.s.A:
            self.missing[where] += 1
            return None
        self.queue.append(k)
        return self.s.name(k)

    def value(self, o, cls, field, k, R):
        t = self.C.lookup(self.C.fields, cls, field) if cls else None
        if isinstance(o, dict):
            ks = set(o)
            if ks == {'m_FileID', 'm_PathID'}:
                return self.target(self.s.ref(k, o), f'{cls}.{field}')
            if ks == {'rid'}:
                r = R.get(o['rid'])
                if not r or not r['type']['class']:
                    return None
                c = r['type']['class']
                d = r['data']
                if set(d) == {'_list'}:
                    return [self.value(x, None, '', k, R) for x in d['_list']]
                if c == 'ComponentDataList' or c.endswith('DataList') and '_list' in d:
                    return [self.value(x, None, '', k, R) for x in d['_list']]
                return {'$type': c, **self.obj(d, c, k, R)}
            if ks == {'classRef'}:
                return o['classRef'].split(',')[0].split('.')[-1].split('+')[-1]
            if 'm_AssetGUID' in o:
                return None
            if ks == {'_serializedGuid'}:
                return bytes(o['_serializedGuid']).hex()
            if 'm_Curve' in o:
                return [[self.num(p['time']), self.num(p['value']), self.num(p['inSlope']), self.num(p['outSlope'])] for p in o['m_Curve']]
            inner = re.sub(r'\[\]|List<|Nullable<|>', '', t).split('.')[-1] if t else None
            return self.obj(o, inner, k, R)
        if isinstance(o, (list, tuple)):
            return [self.value(x, cls, field, k, R) for x in o]
        if t or field in ('Inverse', 'ValidateTargetInstead', 'Enabled'):
            t = t or 'bool'
            e = re.sub(r'\[\]|List<|Nullable<|>', '', t).split('.')[-1]
            if e in self.C.enums and isinstance(o, int):
                return enum_name(self.C, e, o)
            if (t == 'bool' or field in ('Inverse', 'ValidateTargetInstead', 'Enabled')) and o in (0, 1):
                return bool(o)
        return self.num(o)

    def obj(self, d, cls, k, R):
        """one serialized object; a nested SimulationData is merged into its owner"""
        out, base = {}, {}
        ov = self.overrides(d.get('_skirmishOverrides'))
        used = set()
        for f, v in d.items():
            if DROP.search(f) or f == '_skirmishOverrides':
                continue
            if f in ('SimulationData', '_simulationData') and isinstance(v, dict) and set(v) != {'rid'}:
                sc = (self.C.lookup(self.C.fields, cls, f) or '').split('.')[-1]
                if sc not in self.C.fields:  # generic base class: AbstractSystemData<CombatSimulationData>
                    sc = next((n for n in (re.sub('Data$', 'SimulationData', cls), re.sub('OptionData$', 'SimulationData', cls)) if n in self.C.fields), cls)
                out.update(self.obj(v, sc, k, R))
                continue
            key = self.C.lookup(self.C.over, cls, f)
            n = re.sub(r'^<(\w+)>k__BackingField$', r'\1', f)
            if n.startswith('_') and len(n) > 1:
                n = n[1].upper() + n[2:]
            val = self.value(v, cls, f, k, R)
            if key in ov:
                used.add(key)
                new = ov[key]
                if isinstance(new, str):
                    new = self.list_override(key, new, val)
                else:
                    new = self.num(new)
                if new != val:
                    base[n] = val
                val = new
            out[n] = val
        for key in set(ov) - used:
            out.setdefault('$unusedOverrides', {})[key] = ov[key]
        if base:
            out['$campaign'] = {**out.get('$campaign', {}), **base}
        return out

    def list_override(self, key, text, base):
        """lists override entry by entry over the BASE list's length (DetermineCombinedValue); NaN entries keep the base.
        Weapons are different: they turn both lists into one value per tag first (see weapon())"""
        new = json.loads(text)
        if key == 'OVERRIDE_KEY_DamageEfficiencies':
            new = [{'Tag': enum_name(self.C, 'DamageModelTag', e['Tag']), 'Efficiency': e['Efficiency']} for e in new]
            if self.weapon_lists:
                return new
            return [new[i] if i < len(new) and new[i]['Efficiency'] != 'NaN' else b for i, b in enumerate(base or [])]
        if key == 'OVERRIDE_KEY_ResourceCost':
            return [{'TypeOfResource': enum_name(self.C, 'ResourceType', e['TypeOfResource']), 'Amount': e['Amount']} for e in new]
        return new

    def asset(self, k):
        t = self.s.A[k][0]
        R = {r['rid']: r for r in t.get('references', {}).get('RefIds', [])}
        c = self.s.cls(k)
        o = self.obj(t, c, k, R)
        for a in ('_identifier', 'Identifier'):
            o.pop(a, None)
        return c, o


# ---------------------------------------------------------------- 3. sections
def ticks(sec):
    return int(TICK * sec)


class Builder:
    SECTION = {'UnitData': 'units', 'ModelData': 'models', 'VehicleData': 'models', 'WeaponSharedData': 'weapons',
               'ProjectileData': 'projectiles', 'AdaptiveProjectileData': 'adaptiveProjectiles', 'AreaEffectData': 'areas',
               'ExplosionData': 'explosions', 'MultipleComponentBasedBuffData': 'buffs', 'ComponentBasedBuffData': 'buffs',
               'BuffAbilityData': 'abilities', 'MultiStepAbilityData': 'abilities', 'AidAbilityData': 'abilities',
               'TriggerWeaponAbilityData': 'abilities', 'ChargeAbilityData': 'abilities', 'RetreatAbilityData': 'abilities',
               'AutoAbilityInfoData': 'autoAbilityInfos', 'UpgradeData': 'upgrades', 'VeterancyData': 'veterancies',
               'ShieldedAreaData': 'shieldedAreas', 'CoverUnitData': None, 'StructureData': None, 'ResearchData': 'research',
               'ComponentBasedData': 'entities', 'ScarabifiedRealmBuffBaseStatsData': 'faction',
               'AutoAbilityTokenConfigData': 'faction', 'AutoAbilityDelayConfigData': 'faction', 'BeaconData': 'entities'}

    def __init__(self):
        print('classes ...', flush=True)
        self.C = Classes()
        print('bundles ...', flush=True)
        self.s = Store()
        self.w = Writer(self.s, self.C)
        self.out = {n: {} for n in ('units', 'models', 'weapons', 'projectiles', 'adaptiveProjectiles', 'explosions', 'areas', 'buffs',
                                    'abilities', 'autoAbilityInfos', 'upgrades', 'veterancies', 'forces', 'steering', 'shieldedAreas', 'research',
                                    'entities', 'faction')}
        self.skipped = collections.Counter()

    # -- one object per class -------------------------------------------------
    def systems(self, o):
        return {c['$type']: c for c in o.pop('UnitySystemData', None) or [] if c}, None

    def write(self, k):
        c = self.s.cls(k)
        i = self.s.name(k)
        sec = self.SECTION.get(c)
        if sec is None and c.endswith(('ForceData', 'WaveData', 'SwipeData', 'VortexData')):
            sec = 'forces'
        if sec is None and c.startswith('SteeringModel'):
            sec = 'steering'
        if sec is None:
            self.skipped[c] += 1
            return
        if i in self.out[sec]:
            return
        self.out[sec][i] = None  # reserve: cycles
        self.w.weapon_lists = c == 'WeaponSharedData'
        _, o = self.w.asset(k)
        self.w.weapon_lists = False
        f = getattr(self, 'fix_' + c, None)
        if f:
            o = f(i, o, k) or o
        if sec in ('abilities', 'models', 'steering', 'buffs', 'forces', 'entities', 'faction'):
            o = {'$class': c.replace('Data', 'SimulationData') if sec == 'models' else c, **o}
        self.out[sec][i] = o

    def fix_UnitData(self, i, o, k):
        sysd = o.pop('UnitySystemData', None) or []
        by = collections.defaultdict(list)
        for c in sysd:
            if c:
                by[c.pop('$type')].append(c)
        keep = {'CombatData': 'Combat', 'PopulationCostOptionData': 'PopulationCost', 'HeroData': 'Hero', 'ExecuteOnTriggerData': 'ExecuteOnTrigger',
                'ReviverData': 'Reviver', 'EntererData': 'Enterer', 'ConquerorData': 'Conqueror', 'ReservableData': 'Reservable'}
        for c, n in keep.items():
            if by[c]:
                o[n] = by[c][0] if n not in ('ExecuteOnTrigger',) else by[c]
        o['Abilities'] = by['AbilityLinkData']
        slots = [s for d in by['UpgradeSlotsData'] for s in d.get('UpgradeSlots') or []]
        o['UpgradeSlots'] = [{'SlotTag': s.get('SlotTag'), 'SlotType': s.get('SlotType'), 'PreInstalledUpgradeData': s.get('PreInstalledUpgradeData'),
                              'IgnoreUpgradeActions': s.get('IgnoreUpgradeActions'),
                              'AvailableUpgradeOptions': [x.get('Upgrade') or x.get('UpgradeData') or x.get('UpgradeIdentifier') for x in s.get('AvailableUpgradeOptions') or [] if x]}
                             for s in slots]
        t = self.s.A[k][0]
        orders = []
        for r in t.get('references', {}).get('RefIds', []):
            if r['type']['class'] == 'ExecuteAbilityOrder':
                a = self.s.ref(k, r['data']['Ability'])
                if a in self.s.A:
                    orders.append(self.w.target(a))
        o['ButtonAbilities'] = orders
        vet, sk = o.pop('VeterancyData', None), o.pop('VeterancyDataSkirmish', None)
        o['Veterancy'] = sk or vet  # get_VeterancySimulationData: the skirmish set wins when there is one
        if sk:
            o.setdefault('$campaign', {})['Veterancy'] = vet
        o['RetreatBuffIdentifier'] = o.pop('RetreatBuffs', None)
        o['CanEnterCover'] = bool(t.get('CoverConfigurations'))
        for n in ('CoverConfigurations', 'ScriptingLabels'):
            o.pop(n, None)
        o['Models'] = [m for m in o['Models'] if m['Model']]
        o['Vehicles'] = [m for m in o['Vehicles'] if m['Vehicle']]
        self.dropped_unit_systems.update(set(by) - set(keep) - {'AbilityLinkData', 'UpgradeSlotsData'})

    dropped_unit_systems = collections.Counter()

    def member(self, i, o, k):
        by = collections.defaultdict(list)
        for c in o.pop('UnitySystemData', None) or []:
            if c:
                by[c.pop('$type')].append(c)
        ws = []
        for w in by['WeaponData']:
            w['Weapon'] = w.pop('WeaponSharedData', None)
            u = w['Usage']
            w['InSkirmish'] = u == 'All' or 'Skirmish' in str(u).split('|')
            ws.append({'Weapon': w.pop('Weapon'), **w})
        o['Weapons'] = ws
        for c in by:
            if c == 'CombatStyleAnimationSetData':
                o['HasCombatStyleAnimationSets'] = True
        for a in ('LastStandPreviewConfig', 'MaterialType', 'WorkInProgress3DModel', 'WorkInprogressCombatDirectorConfig', 'VisualMeleeDamagePerMinute',
                  'VisualRangedDamagePerMinute', 'MeleeWeapon', 'FrustumCullingDistance', 'VisibilityDistanceGroup', 'CustomCircleDimensions',
                  'SmoothGroundSnapPull', 'SmoothGroundSnapSpeed', 'SmoothGroundSnapMinStrength', 'SubModelSorting', 'AnimatorParameterNames',
                  'HitAnimationLayerName', 'AnimationConfig', 'RootJoint', 'CampaignPuppetPrefabInfo', 'AbilitiesPuppetPrefabInfo', 'Material',
                  'EnableSecondaryRaycast', 'ApplyAnimatorOverrideOnInit', 'SuspensionModel', 'FloorSampleType', 'DestructionSetData',
                  'AudioImpactMaterial', 'StandingIdleInterval', 'TLSScoreValue', 'ShowInArmyPainter'):
            o.pop(a, None)
        if 'DeathExplosionData' in o:
            o['DeathExplosionIdentifier'] = o.pop('DeathExplosionData')

    def fix_ModelData(self, i, o, k):
        self.member(i, o, k)

    fix_VehicleData = fix_ModelData

    def fix_WeaponSharedData(self, i, o, k):
        t = self.s.A[k][0]
        ext = t['Extensions']
        # ModifySimulationData: weapons with hit chance, area of effect or burst interval are never "per minute"
        if ext & (0x80 | 0x40 | 0x100000):
            if o['DamagePerMinute']:
                o['$note'] = 'DamagePerMinute was set in the asset, switched off by ModifySimulationData (Extensions)'
            o['DamagePerMinute'] = False
        hc = o.pop('HitchancePerSize')
        o['HitChancePerSize'] = dict(zip(('Regular', 'Big', 'Small'), hc))  # order of EnumUtil<ModelSize>.Values without None
        o['BurstInterval'] = []
        for e in t['BurstIntervalV2']:
            lo = max(0, ticks(e['Min']))
            o['BurstInterval'].append({'Type': enum_name(self.C, 'IntervalType', e['Type']) if 'IntervalType' in self.C.enums else e['Type'],
                                       'Min': lo, 'Max': max(lo, ticks(e['Max'])), 'Barrels': e['Barrels'],
                                       'MinSeconds': self.w.num(e['Min']), 'MaxSeconds': self.w.num(e['Max'])})
        o.pop('BurstIntervalV2', None)
        o['ResetCooldownSeconds'] = o['ResetCooldown']
        o['ResetCooldown'] = ticks(t['ResetCooldown'])
        tags = [n for v, n in sorted(self.C.enums['DamageModelTag'].items()) if v >= 0]
        base = {e['Tag']: e['Efficiency'] for e in (o.get('$campaign') or {}).get('DamageEfficiencies', o['DamageEfficiencies'])}
        new = {e['Tag']: e['Efficiency'] for e in o.pop('DamageEfficiencies') if e['Efficiency'] != 'NaN'}
        eff = lambda d: [self.w.num(d.get(n, 1)) for n in tags]
        o['ExtensionBits'] = ext
        o['DamageEfficiency'] = eff({**base, **new})
        if 'DamageEfficiencies' in o.get('$campaign', {}):
            o['$campaign']['DamageEfficiency'] = eff(base)
            del o['$campaign']['DamageEfficiencies']
        vw = self.s.ref(k, t['VisualWeapon'])
        o['RangedWeaponProjectileVelocity'] = 0
        if vw in self.s.A:
            o['RangedWeaponProjectileVelocity'] = self.w.num(self.s.A[vw][0].get('ProjectileVelocity', 0))
        elif vw:
            o['RangedWeaponProjectileVelocity'] = None
        o['ProjectileIdentifier'] = o.pop('Projectile', None)
        o['AdaptiveProjectileIdentifier'] = o.pop('AdaptiveProjectile', None)
        o['AttachedCombiWeaponSimulationDataIdentifier'] = o.pop('AttachedCombiWeaponSharedData', None)
        o['SharedAimBoneWeaponIdentifier'] = o.pop('SharedAimBoneWeaponSharedData', None)
        o['AreaForce'] = o.pop('AreaDamageForce', None)
        o['TypedTags'] = o.pop('Tags', [])
        for b in o['Buffs']:
            b.pop('$type', None)
        for a in ('VisualBurstInterval', 'HideBarrelMesh', 'HideBarrelMeshes', 'ForceVisualizeAsPersistent', 'FakePersistentAttackDurationMin',
                  'FakePersistentAttackDurationMax', 'RelaxAfterSeconds', 'OverkillDamageThreshHold', 'VisualDPSAccuracy', 'ForceLifetimeLooping',
                  'SFXLoopLifetime', 'SharedAimBoneWeaponIdentifier', 'VisualMeleeWeapon', 'AttackChargingAnimation', 'SpecialAttackAnimation'):
            o.pop(a, None)
        if ext & 0x40:  # CreateAreaEffectDataForExtension
            a = {'$from': 'weapon ' + i, 'ImpactRadius': o['AreaDamageRadius'], 'DestructionRadius': 0, 'Shape': o['AreaDamageShape'],
                 'ConeAngle': o['AreaDamageConeAngle'], 'ImpactDamage': o['Damage'], 'BlastDamage': self.w.num(o['AreaBlastDamage'] / 60 / TICK),
                 'ArmorPenetration': o['ArmorPenetration'], 'InvulnerabilitySavePenetration': o['InvulnerabilitySavePenetration'],
                 'GarrisonStructureDamageFraction': o['GarrisonStructureDamageFraction'],
                 'GarrisonedUnitDamageFraction': o['GarrisonedUnitDamageFraction'], 'Delay': 0, 'ExplosionDelay': 0,
                 'DamageTarget': o['AreaDamageTarget'], 'PowerLevel': o['AreaForcePowerLevel'], 'DamageEfficiency': o['DamageEfficiency']}
            self.out['areas']['aoe_' + i] = a
            o['AreaOfEffect'] = 'aoe_' + i
        else:
            o['AreaOfEffect'] = None

    def fix_ProjectileData(self, i, o, k):
        for a in ('ProjectileVisual', 'VisualProjectile', 'Trail'):
            o.pop(a, None)
        o['UnitySystemData'] = o.get('UnitySystemData') or []
        if not o['UnitySystemData']:
            del o['UnitySystemData']
        e = 'aoe_' + i  # CreateExplosionData, then ExplosionData.CreateAreaEffectData
        o['ExplosionIdentifier'] = e
        x = {'$from': 'projectile ' + i}
        for a, b in (('ImpactRadius', 'ImpactRadius'), ('DestructionRadius', 'DestructionRadius'), ('ImpactDamage', 'ImpactDamage'),
                     ('BlastDamage', 'BlastDamage'), ('ArmorPenetration', 'ArmorPenetration'),
                     ('InvulnerabilitySavePenetration', 'InvulnerabilitySavePenetration'), ('DamageTarget', 'DamageTarget'),
                     ('DamageEfficiencies', 'DamageEfficiencies'), ('HitTargetStatusEffects', 'HitTargetStatusEffects'),
                     ('StatusEffectDuration', 'StatusEffectDuration'), ('ForceTarget', 'ForceTarget'), ('PowerLevel', 'PowerLevel'),
                     ('Force', 'ImpactForce'), ('ForceRandomness', 'ImpactForceRandomness'), ('ForceRadiusUsage', 'ImpactForceRadiusUsage')):
            if b in o:
                x[a] = o[b]
        x['Delay'] = 0
        x['AreaOfEffect'] = 'aoe_' + e
        self.out['explosions'][e] = x
        self.area_of_explosion(e, x)

    def area_of_explosion(self, e, x):
        a = {'$from': 'explosion ' + e, 'Shape': 'Circle'}
        a['Shape'] = enum_name(self.C, 'ShapeType', 1)
        for n in ('ImpactRadius', 'DestructionRadius', 'ImpactDamage', 'BlastDamage', 'ArmorPenetration', 'InvulnerabilitySavePenetration',
                  'GarrisonStructureDamageFraction', 'GarrisonedUnitDamageFraction', 'DamageEfficiencies', 'DamageTarget', 'Delay',
                  'HitTargetStatusEffects', 'StatusEffectDuration'):
            if n in x:
                a[n] = x[n]
        self.out['areas']['aoe_' + e] = a

    def fix_ExplosionData(self, i, o, k):
        o['AreaOfEffect'] = 'aoe_' + i
        self.area_of_explosion(i, o)

    def fix_VeterancyData(self, i, o, k):
        # ModifySimulationData overwrites the simulation copy with the asset's own list
        o['RequiredExperiencePerLevel'] = [e['ExperiencePoints'] for e in self.s.A[k][0]['RequiredExperiencePerLevel']]
        o.pop('Levels', None)
        for b in o.get('LevelBuffs', []):
            b['BuffComponents'] = [short(x['$type']) for x in b['BuffComponents'] if x and x['$type'] != 'BuffComponentData']

    def fix_MultipleComponentBasedBuffData(self, i, o, k):
        each = o.pop('EachBuffComponents', None) or {}
        o['Buffs'] = [flat_buff(s['Components']) for s in each.get('ComponentSets', [])]
        o['Common'] = flat_buff(o.pop('CommonComponents', None) or [])

    def fix_ComponentBasedBuffData(self, i, o, k):
        o['Buffs'] = [flat_buff(o.pop('Components', None) or [])]
        o['Common'] = {}

    # -- run ------------------------------------------------------------------
    def run(self, roots):
        for r in roots:
            k = self.s.ids.get(r)
            if not k:
                print('MISSING ROOT', r)
                continue
            self.w.queue.append(k)
        seen = set()
        while self.w.queue:
            k = self.w.queue.pop()
            if k not in seen:
                seen.add(k)
                self.write(k)


def short(t):
    return re.sub(r'(Buff)?ComponentData$', '', t)


def flat_buff(comps):
    """a list of buff components -> {'Stat': .., 'AbsoluteModifier': .., tags, radius ...}"""
    o, stats = {}, []
    for c in comps:
        if not c:
            continue
        t = c['$type']
        d = {a: b for a, b in c.items() if a != '$type'}
        if t == 'BuffComponentData':
            continue
        if t == 'BuffModifierComponentData':
            o.update(d)
        elif d:
            o[short(t)] = d
        else:
            stats.append(short(t))
    marks = [s for s in stats if s in ('FollowOwner', 'Area', 'NonStacking', 'Marker', 'ProcessBuffByOwner', 'Global', 'BattleSlotEffectScope', 'Default',
                                       'ScarabifiedRealmRadiusResolver')]
    st = [s for s in stats if s not in marks]
    return {**({'Stat': st[0] if len(st) == 1 else st} if st else {}), **o, **({'Flags': marks} if marks else {})}


# ---------------------------------------------------------------- 4. GameConfiguration
# The game's Config/config.dat is a password-protected zip and is left alone. Two readable sources:
#  - the class constructor in GameAssembly.dll (defaults for what the file does not set)
#  - github.com/NewbornAI/DoW-study (MIT) notes/game-settings.md, a listing of the shipped game_settings.xml, commit be6dcbb (2026-12-29)
STUDY = {
    'TickRate': 16, 'AIUpdateTickCount': 4, 'RecordReplay': True, 'MinimumIncomingDamageRatio': 0.1, 'DamageReductionPerArmor': 0.08,
    'MaxArmor': 10, 'ArmorOfContemptPerKill': 200, 'InvulnerabilitySaveVisualCooldown': 5, 'MeleeSpecialistMeleeDamageTakenMultiplier': 0.7,
    'ShootIntoMeleeFightMultiplier': 0.7, 'InfantryStandingAttackConeAngle': 360, 'InfantryMovingDamageModifier': 0.7,
    'InfantryMovingVisualAccuracyModifier': 0.7, 'StealthUnitsVisualHitAccuracyModifier': 0.7, 'AttachmentDamageSplitBiasThresholdFactor': 1.2,
    'BiasedAttachmentDamageSplit': 0.9, 'UnitDeathCostRefundPercentage': 0.5, 'ConstructionSiteRemovedRefundPercentage': 0.5,
    'MinMemberHealthFractionAfterReinforce': 0.001, 'EnableReinforceEverywhere': True, 'EnableThreatAwareRetreat': True,
    'RetreatReactionForceThreshold': 15, 'UnitDelayScale': 1, 'EnableAutoAbilities': True, 'EnableChaseInFow': False,
    'EnableNoosphereVisionSystem': True, 'NoosphereVisionUnitBaseRadiusWeight': 0.8, 'NoosphereVisionHeatPointRadius': 18,
    'NoosphereVisionHeatDelayMaxDistance': 50, 'SpawnLordRatingMultiplier': 1, 'SpawnLordRatingMultiplierEasy': 0.7,
    'SpawnLordRatingMultiplierMedium': 1, 'SpawnLordRatingMultiplierHard': 1.3, 'SpawnLordRatingMultiplierVeryHard': 1.5,
    'GameDifficultyHardEnemyVeterancy': 3, 'GameDifficultyInsaneEnemyVeterancy': 7, 'SelectionDragThresholdPixelsAt1080p': 80,
    'SelectionDragMinHoldSeconds': 0.1, 'PickingThreshold': 2.3, 'SelectionCircleAdditionalGlobalIncrease': -0.4, 'QuickSaveInputDelay': 2,
    'QuickLoadInputDelay': 10, 'UnitDefensiveMeleeEngagementRange': 20, 'UnitDefensiveMeleeDisengagementRange': 30,
    'UnitDefensiveMeleeEngagementRange_MeleeOnly': 50, 'UnitDefensiveMeleeDisengagementRange_MeleeOnly': 60,
    'UnitDefensiveRangedEngagementRange': 20, 'UnitDefensiveRangedDisengagementRange': 30, 'UnitDefensiveUnprovokedEngagementRange': 16,
    'UnitAttackMoveEngagementRange': 30, 'UnitAttackMoveAidRange': 60, 'CullingEnabled': True, 'FrustumCullingRangeMin': 15, 'CullOverheadUI': True,
    'UseTimeSlicingForUI': False, 'UseTimeslicingForModelInstanceVfx': False, 'UseLODForModelInstanceVfx': False, 'EnableCorpses': True,
    'EnableCorpsePartEntities': False, 'EnableSimpleDestructibles': True, 'EnableTargetableDestructibles': True, 'AnimatedECSObjects': True,
    'SpawnECSEffects': True, 'SpawnECSLights': True, 'LoadECSBackgroundSubScenes': True, 'LOD0CapEnabled': True, 'LOD0UnitCount': 3,
    'LOD0CacheSize': 16, 'LOD0ForceOn': False, 'LOD0SequentialProcessing': False, 'LOD0LimitBakePerFrame': 0,
    'CullingRangeLOD0Tiny': 20, 'CullingRangeLOD0Small': 25, 'CullingRangeLOD0Medium': 32, 'CullingRangeLOD0Large': 35, 'CullingRangeLOD0Huge': 40,
    'CullingRangeLOD3Tiny': 40, 'CullingRangeLOD3Small': 50, 'CullingRangeLOD3Medium': 60, 'CullingRangeLOD3Large': 70, 'CullingRangeLOD3Huge': 80,
    'CullingRangeLOD4Tiny': 110, 'CullingRangeLOD4Small': 120, 'CullingRangeLOD4Medium': 130, 'CullingRangeLOD4Large': 140, 'CullingRangeLOD4Huge': 150,
    'CullingRangeLOD5Tiny': 230, 'CullingRangeLOD5Small': 260, 'CullingRangeLOD5Medium': 310, 'CullingRangeLOD5Large': 360, 'CullingRangeLOD5Huge': 400,
    'CullingRangeModifierLow': 0.8, 'CullingRangeModifierMedium': 1, 'CullingRangeModifierHigh': 1.25, 'CullingRangeModifierUltra': 1.5,
    'DynamicDecalVFXDisabled': False, 'StaticDecalVFXDisabled': False, 'DisableExplosionVFX': False, 'VFXDisabled': False, 'ProjectilesDisabled': False,
    'CheckUnitLimit': True, 'UnitLimitWarningThreshold': 150, 'UnitLimitErrorThreshold': 200, 'MaxWorkUnitsPerCoDiFloodSearch': 2560000,
    'SimulationThreadDelayMs': 0, 'VisualizationThreadDelayMs': 0, 'MultiplayerPlaybackSpeedSlowdownThreshold': 0.2,
    'MultiplayerPlaybackSpeedRecoverThreshold': 0.9, 'UnloadUnusedAssets': True, 'UnityQualityLevelOverride': 'Medium',
    'ChargeMeleeRangeIncrease': 4, 'ChargeMeleeIncreaseTimeIn': 1, 'ChargeMeleeIncreaseTimeOut': 3,
    'FallbackGarrisonStructureDamageFraction': 0.5, 'FallbackGarrisonedUnitDamageFraction': 0.5}
COMBAT = re.compile(r'Tick|UnitRadius|DisableCombatDirector$|InfantryStanding|InfantryMoving|StealthUnits|KilogramsPer|DamageToForce|DefaultDying|Armor|'
                    r'IncomingDamage|Invulnerability|Reaction|FogOfWar|ChaseInFow|UnitDefensive|UnitAttackMove|MaxWeaponRange|AttackOrder|'
                    r'ArbitraryClearance|ColliderSafety|MaxClearance|UnitDelay|ShootInto|VehicleRunOver|SignatureMelee|MinMemberHealth|MeleeRange|'
                    r'ChargeMelee|Garrison|MeleeSpecialist|DamageSplit|AutoAbilities|SkirmishOverrides|CoDiVehicle|ThreatAware|Retreat|ProjectilesDisabled|'
                    r'SgModels|BraceForImpact')


def config(C):
    cs = open(CS + 'KingArt.GameConfig.Public/Configs/Configurations/GameConfiguration.cs').read()
    fields = [(int(m[4], 16), m[1], (m[2] or m[3]).lstrip('_')) for m in re.finditer(
        r'private (?!static)(\S+) (?:<(\w+)>k__BackingField|_(\w+)); //Field offset: 0x([0-9A-F]+)', cs)]
    asm = subprocess.run(['objdump', '-d', '-M', 'intel', '--no-show-raw-insn', '--start-address=0x183935460', '--stop-address=0x183935ea3', DLL],
                         capture_output=True, text=True).stdout
    mem = {}
    size = {'BYTE': 1, 'WORD': 2, 'DWORD': 4, 'QWORD': 8}
    for m in re.finditer(r'mov\s+(BYTE|WORD|DWORD|QWORD) PTR \[(?:rcx|rdi)\+0x([0-9a-f]+)\],0x([0-9a-f]+)', asm):
        n = size[m[1]]
        for j, b in enumerate((int(m[3], 16) & (1 << 8 * n) - 1).to_bytes(n, 'little')):
            mem[int(m[2], 16) + j] = b
    vals, src = {}, {}
    for off, typ, name in fields:
        name = name[0].upper() + name[1:]
        raw = lambda n: bytes(mem.get(off + j, 0) for j in range(n))
        if typ == 'bool':
            d = bool(raw(1)[0])
        elif typ == 'float':
            d = float('%.7g' % struct.unpack('<f', raw(4))[0])
        elif typ == 'int':
            d = struct.unpack('<i', raw(4))[0]
        elif typ in C.enums:
            d = enum_name(C, typ, struct.unpack('<i', raw(4))[0])
        else:
            d = None
        touched = off in mem
        if name in STUDY:
            vals[name], src[name] = STUDY[name], 'study'
            if touched and STUDY[name] != d:
                src[name] = 'study (class default %s)' % d
        else:
            vals[name] = d
            src[name] = 'class default' if touched else 'not set by the class, 0/off'
            if d is None:
                src[name] = 'array or text, not read'
    missing = set(STUDY) - set(vals)
    if missing:
        print('WARN config names not in the class:', missing)
    return vals, src


def extra(name):
    f = os.path.join(EXTRA, name)
    return json.load(open(f)) if os.path.exists(f) else {}


# ---------------------------------------------------------------- 5. passive effects
def walk_dicts(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from walk_dicts(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk_dicts(v)


def passives(d, uid):
    """abilities a unit owns when it appears: linked ones, and those assigned by its preinstalled upgrades (recursively)"""
    u = d['units'][uid]
    found, todo = {}, [(a.get('Ability'), 'unit') for a in u['Abilities']]
    direct = []
    for s in u['UpgradeSlots']:
        if s['PreInstalledUpgradeData']:
            up = d['upgrades'].get(s['PreInstalledUpgradeData']) or {}
            for e in walk_dicts(up.get('UpgradeEffects')):
                if e.get('$type') == 'AssignAbilityActionConfigData':
                    todo.append((e.get('Ability'), 'upgrade ' + s['PreInstalledUpgradeData']))
                elif e.get('$type') == 'CreateOwnedBuffActionData':
                    direct.append({'From': s['PreInstalledUpgradeData'], 'Buff': e})
    while todo:
        a, via = todo.pop(0)
        if not a or a in found or a not in d['abilities']:
            continue
        ab = d['abilities'][a]
        found[a] = {'Execution': ab.get('Execution'), 'Via': via}
        for n in ('OnRegisterAbilityActions',):
            for e in walk_dicts(ab.get(n)):
                if e.get('$type') == 'AssignAbilityActionConfigData':
                    todo.append((e.get('Ability'), 'ability ' + a))
    return found, direct


def pack_unit(c, donor):
    """what a pack unit changes against its donor, both from the running game (unitcards.json)"""
    names = {'armor': 'Armor', 'invuln': 'InvulnerabilitySave', 'vision': 'VisionRange', 'range': 'RangedCombatRange', 'meleeSpecialist': 'IsMeleeSpecialist',
             'style': 'DefaultStyle', 'flying': 'FlyingType', 'hero': 'IsHeroUnit', 'rating': 'Rating', 'tag': 'Combat.Tag'}
    wn = {'damage': 'Damage', 'blast': 'AreaBlastDamage', 'radius': 'AreaDamageRadius', 'perSec': 'DamagePerSec', 'ap': 'ArmorPenetration',
          'savePen': 'InvulnerabilitySavePenetration', 'min': 'MinRange', 'max': 'MaxRange', 'cooldown': 'CooldownDuration', 'charge': 'ChargeDuration',
          'shoot': 'ShootDuration', 'eff': 'DamageEfficiency', 'perMinute': 'DamagePerMinute', 'type': 'Type', 'state': 'EnablingState'}
    pn = {'impact': 'ImpactDamage', 'blast': 'BlastDamage', 'radius': 'ImpactRadius', 'ap': 'ArmorPenetration'}
    o = {'Donor': c['donor'], 'Unit': {names[k]: c[k] for k in names if c[k] != donor[k]}, 'Members': []}
    if len(c['members']) != len(donor['members']):
        o['$differentMembers'] = True
    for m, dm in zip(c['members'], donor['members']):
        x = {'DonorModel': dm['id'], 'Model': m['id'], 'Amount': m['n'], 'MaxHealth': m['hp'], 'Speed': m['speed'], 'Weapons': []}
        same = len(m['weapons']) == len(dm['weapons'])
        if m['tag'] != dm['tag']:
            x['Tag'] = m['tag']
        for i, w in enumerate(m['weapons']):
            dw = dm['weapons'][i] if same else {}
            ch = {wn[k]: w[k] for k in wn if k in w and w[k] != dw.get(k)}
            p, dp = w.get('projectile'), dw.get('projectile')
            if p != dp:
                ch['Projectile'] = {pn[k]: p[k] for k in p if not dp or p[k] != dp[k]} if p else None
            x['Weapons'].append({'DonorWeapon': dw.get('id'), 'Weapon': w['id'], **ch})
        o['Members'].append(x)
    return o


def main():
    b = Builder()
    cards = json.load(open(CARDS))
    options = {o['unit'] for o in cards['options'] if re.match(r'bdg_(spm|ork|adm|nec)_', o['building']) and not o['hidden']}
    by = {u['id']: u for u in cards['units']}
    pack = {o['unit'] for o in cards['options']} - options
    donors = {u['donor'] for u in cards['units'] if u['donor']}
    fights = options | {by[p]['donor'] for p in pack if p in by and by[p]['donor']}
    roots = [('UnitData', u) for u in sorted(fights | donors)]
    roots += [('MultipleComponentBasedBuffData', x) for x in ('buff_skirmish', 'buff_nec_scarabified_realm_areabuff',
                                                              'buff_ork_banner_overcharge', 'buff_ork_bbossuniq_waaaghcry')]
    roots += [('ComponentBasedBuffData', 'buff_stealth_incoming_damage_multiplier')]
    roots += [(c, i) for (c, i) in b.s.ids if c in ('ScarabifiedRealmBuffBaseStatsData', 'AutoAbilityTokenConfigData', 'AutoAbilityDelayConfigData')]
    roots = [r for r in roots if r in b.s.ids or print('MISSING ROOT', r)]
    b.run(roots)
    d = b.out
    vals, src = config(b.C)
    for u, o in d['units'].items():
        o['InFights'] = u in fights
        if u in fights:
            f, direct = passives(d, u)
            o['StartAbilities'] = f
            if direct:
                o['StartBuffs'] = direct
    d['packUnits'] = {p: pack_unit(by[p], by[by[p]['donor']]) for p in sorted(pack) if p in by and by[p]['donor'] in by}
    enums = {}
    for n in ('CombatState', 'CombatInteractionType', 'CombatStyle', 'CombatStance', 'WeaponExtensionType', 'WeaponUsageFlags', 'DamageModelTag', 'ModelSize',
              'AffiliationType', 'ShapeType', 'InfluenceLevel', 'ReactionType', 'ForceType', 'StatusEffectType', 'UnitFlyingType', 'IntervalType',
              'AbilityExecution', 'AbilityTag', 'AbilityTargetType', 'AbilityBlockingType', 'BuffApplicationTarget', 'BuffActivationType', 'AidAbilityType',
              'AidBehaviour', 'Faction', 'CombatStyleChange', 'AvoidancePrio', 'WeaponDeathType', 'UpgradeSlotType', 'ResourceType'):
        if n in b.C.enums:
            enums[n] = {v: k for k, v in b.C.enums[n].items()}
        else:
            print('WARN no enum', n)
    out = {'meta': {'game': 'build 27447005 (Patch 2)', 'values': 'skirmish values; campaign values that differ are under $campaign',
                    'tickRate': TICK, 'script': 'tools/extract.py',
                    'counts': {k: len(v) for k, v in d.items()}},
           'enums': enums, 'config': vals, 'configSource': src, 'avoidanceClassDefaults': extra('avoidance.json'), 'reactions': extra('reactions.json'), **d}
    json.dump(out, open(os.path.join(PRIVATE, 'sim_data.json'), 'w'), indent=1)
    print('counts', out['meta']['counts'])
    print('classes not written', b.skipped.most_common())
    print('unit systems not written', dict(b.dropped_unit_systems))
    print('references to art or structures, not followed', b.w.missing.most_common(40))


if __name__ == '__main__':
    main()
