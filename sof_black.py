"""Read SOF BLACK v1 definitions and collect direct default-appearance bindings.

The schema is deliberately class-specific. BLACK has no field type tags or
field lengths. A wrong guess can otherwise turn arbitrary data into a path.
Only the supplied resource reader performs I/O, and only for SOF definitions.
"""
from __future__ import annotations

import re
import struct


_BASE = "res:/dx9/model/spaceobjectfactory/"
_NAME = re.compile(r"[a-zA-Z0-9_-]{1,128}")
_PATH = re.compile(r"res:/[a-z0-9_./ -]{1,1019}")
_MAX_OBJECTS = 100_000


def _fields(strings="", words="", flags="", vec2="", vec3="", vec4="", **objects):
    """Words include unused float32s. Vectors and matrices are only skipped."""
    for kind, names in (("str", strings), ("word", words), ("bool", flags),
                        (8, vec2), (12, vec3), (16, vec4)):
        for name in names.split():
            objects[name] = kind
    return objects


# Object names omit EveSOFData. '*' is a counted list, '@' an inline body.
# In particular GenericShader.parameters and HullArea.parameters differ.
_SCHEMA = {
    "Hull": _fields(
        "name description category geometryResFilePath modelRotationCurvePath",
        "impactEffectType buildClass", "isSkinned sof6 enableDynamicBoundingSphere",
        vec3="shapeEllipsoidCenter shapeEllipsoidRadius audioPosition", vec4="boundingSphere",
        opaqueAreas="*HullArea", transparentAreas="*HullArea", additiveAreas="*HullArea",
        distortionAreas="*HullArea", decalAreas="*HullArea", depthAreas="*HullArea",
        spriteSets="*HullSpriteSet", spotlightSets="*HullSpotlightSet", lightSets="*HullLightSet",
        spriteLineSets="*HullSpriteLineSet", instancedMeshes="*InstancedMesh",
        planeSets="*HullPlaneSet", hazeSets="*HullHazeSet", banners="*HullBanner",
        bannerSets="*HullBannerSet", decalSets="*HullDecalSet", hullDecals="*HullDecal",
        booster="HullBooster", defaultPattern="PatternPerHull",
        children="*HullChild", childSets="*HullChildSet", soundEmitters="*HullSoundEmitter",
        controllers="*HullController", animations="*HullAnimation", locatorTurrets="*HullLocator",
        locatorSets="*HullLocatorSet|HullLocatorSetGroup"),
    "InstancedMesh": _fields("name geometryResPath instanceGeometryResPath shader",
                             "lowestLodVisible", textures="*Texture", parameters="*Parameter",
                             instances="instances"),
    "HullArea": _fields("name shader visibilityGroup", "index count blockedMaterials areaType",
                        textures="*Texture", parameters="*Parameter"),
    "Texture": _fields("name resFilePath"),
    "Parameter": _fields("name", vec4="value"),
    "Material": _fields("name", parameters="*Parameter", textures="*Texture"),
    "Pattern": _fields("name", layer1="PatternLayer", layer2="PatternLayer",
                       projections="*PatternPerHull"),
    "PatternLayer": _fields("textureName textureResFilePath",
                            "projectionTypeU projectionTypeV materialSource",
                            "isTargetMtl1 isTargetMtl2 isTargetMtl3 isTargetMtl4"),
    "PatternPerHull": _fields("name", transformLayer1="PatternTransform",
                              transformLayer2="PatternTransform"),
    "PatternTransform": _fields(flags="isMirrored", vec3="position scaling", vec4="rotation"),
    "HullDecalSet": _fields("name visibilityGroup", items="*HullDecalSetItem"),
    "HullDecal": _fields("name shader", "usage groupIndex boneIndex meshIndex glowColorType",
                         vec3="position scaling", vec4="rotation", textures="*Texture",
                         parameters="*Parameter", indexBuffer="indices"),
    "HullDecalSetItem": _fields(
        "name visibilityGroup", "usage logoType meshIndex boneIndex glowColorType groupIndex",
        vec3="position scaling", vec4="rotation", textures="*Texture", parameters="*Parameter",
        indexBuffer="indices", indexBuffers="*DecalIndexBuffer"),
    "DecalIndexBuffer": {"indexBuffer": "bytes"},
    "HullSpriteSet": _fields("name visibilityGroup", flags="skinned", items="*HullSpriteSetItem"),
    "HullSpriteSetItem": _fields(
        "name", "blinkRate minScale maxScale blinkPhase colorType intensity boneIndex falloff groupIndex saturation",
        vec3="position", light="PointLightAttachment"),
    "HullSpriteLineSet": _fields("name visibilityGroup", flags="skinned", items="*HullSpriteLineSetItem"),
    "HullSpriteLineSetItem": _fields(
        "name", "groupIndex boneIndex colorType spacing blinkPhaseShift blinkPhase blinkRate "
        "minScale maxScale intensity falloff", flags="isCircle", vec3="position scaling", vec4="rotation"),
    "HullSpotlightSet": _fields(
        "name visibilityGroup coneTextureResPath glowTextureResPath", "zOffset", "skinned",
        items="*HullSpotlightSetItem"),
    "HullSpotlightSetItem": _fields(
        "name", "coneIntensity flareIntensity groupIndex spriteIntensity boneIndex colorType",
        flags="boosterGainInfluence", vec3="spriteScale", transform=64, light="SpotLightAttachment"),
    "SpotLightAttachment": _fields(
        words="intensity innerAngleMultiplier outerAngleMultiplier innerScaleMultiplier outerScaleMultiplier",
        vec3="translation"),
    # A single set can interleave point lights and spotlights.
    "HullLightSet": _fields("name visibilityGroup", items="*HullLightSetItem|HullLightSetSpotLight"),
    "HullLightSetSpotLight": _fields(
        "name", "boneIndex lightColor radius innerRadius innerAngle outerAngle brightness",
        vec3="position", vec4="rotation"),
    "HullLightSetItem": _fields(
        "name", "boneIndex lightColor radius innerRadius brightness noiseAmplitude noiseFrequency",
        vec3="position"),
    "HullPlaneSet": _fields(
        "name visibilityGroup layer1MapResPath layer2MapResPath maskMapResPath", "usage atlasSize",
        "skinned", vec4="planeData", items="*HullPlaneSetItem"),
    "HullPlaneSetItem": _fields(
        "name", "boneIndex colorType groupIndex intensity maskMapAtlasIndex blinkRate blinkPhase blinkMode saturation",
        vec3="position scaling",
        vec4="rotation color layer1Scroll layer1Transform layer2Scroll layer2Transform",
        lights="*PointLightAttachment"),
    "HullHazeSet": _fields("name visibilityGroup", flags="skinned", items="*HullHazeSetItem"),
    "HullHazeSetItem": _fields(
        "name", "colorType hazeBrightness hazeFalloff sourceBrightness sourceSize boneIndex saturation",
        flags="boosterGainInfluence", vec3="position scaling", vec4="rotation", lights="*PointLightAttachment"),
    "PointLightAttachment": _fields(
        words="innerScaleMultiplier intensity outerScaleMultiplier noiseAmplitude noiseFrequency "
              "noiseOctaves saturation", vec3="translation", vec4="rotation"),
    "HullBanner": _fields("name visibilityGroup", "usage angleX angleY boneIndex",
                          vec3="position scaling", vec4="rotation",
                          lightOverride="HullBannerLight"),
    "HullBannerLight": {},
    "HullBannerSet": _fields("name visibilityGroup", banners="*HullBannerSetItem"),
    "HullBannerSetItem": _fields("name", "usage angleX angleY boneIndex",
                                 vec3="position scaling", vec4="rotation",
                                 light="PointLightAttachment"),
    "HullBooster": _fields(flags="alwaysOn", items="*HullBoosterItem"),
    "HullBoosterItem": _fields(words="atlasIndex0 atlasIndex1 lightScale", flags="hasTrail",
                               vec4="functionality", transform=64),
    "HullChild": _fields("name redFilePath", "groupIndex id", vec3="position translation scaling", vec4="rotation"),
    "HullChildSet": _fields("name visibilityGroup", items="*HullChildSetItem"),
    "HullChildSetItem": _fields("name redFilePath", "groupIndex", vec3="position translation scaling",
                                vec4="rotation"),
    "HullSoundEmitter": _fields("name", vec3="position", vec4="rotation", prefix="wide"),
    "HullController": _fields("path visibilityGroup"),
    "HullAnimation": _fields("name", "id startRotationTime endRotationTime startRate endRate",
                             vec4="startRotationValue endRotationValue"),
    "HullLocator": _fields("name", transform=64),
    "HullLocatorSet": _fields("name", locators="*Transform"),
    "HullLocatorSetGroup": _fields("name", locatorSets="*HullLocatorSet"),
    "Transform": _fields(words="boneIndex", vec3="position scaling", vec4="rotation"),
    "Faction": _fields(
        "name description resPathInsert defaultPatternLayer1MaterialName",
        "materialUsageMtl1 materialUsageMtl2 materialUsageMtl3 materialUsageMtl4",
        "useNewAreaTypes", areas="*FactionHullArea", decals="*FactionDecal",
        spriteSets="*FactionSpriteSet", defaultPattern="PatternLayer",
        areaTypes="Area", colorSet="FactionColorSet", logoSet="LogoSet",
        spotlightSets="*FactionSpotlightSet", planeSets="*FactionPlaneSet",
        children="*FactionChild", visibilityGroupSet="FactionVisibilityGroupSet"),
    "Area": dict.fromkeys("Primary Glass Sails Reactor Darkhull Rock Ornament SimplePrimary Monument".split(),
                          "AreaMaterial"),
    "AreaMaterial": _fields("material1 material2 material3 material4", "colorType",
                            vec4="generalGlowColor"),
    "LogoSet": dict.fromkeys("Primary Secondary Tertiary Marking_01 Marking_02".split(), "Logo"),
    "Logo": {"textures": "*Texture"},
    "FactionVisibilityGroupSet": {"visibilityGroups": "*GenericString"},
    "FactionColorSet": _fields(vec4=(
        "Black Blue Booster Cyan Darkhull Fire Glass Green Hull Killmark Orange Primary "
        "PrimaryBanner PrimaryBillboard PrimaryForcefield PrimaryFx PrimaryHologram PrimaryLight "
        "PrimarySpotlight Reactor Red Secondary SecondaryForcefield SecondaryFx SecondaryHologram "
        "SecondaryLight SecondarySpotlight Tertiary TertiaryHologram TertiaryLight TertiarySpotlight "
        "White WhiteLight Yellow TEMP_Haze Reactor2 State0 State1 State2 State3 "
        "StateVulnerable StateInvulnerable PrimaryWarpFx PrimaryDockedFX")),
    "FactionChild": _fields("name", "groupIndex", "isVisible"),
    "FactionHullArea": _fields("name", parameters="*Parameter"),
    "FactionDecal": _fields("name shader", "groupIndex", "isVisible",
                            textures="*Texture", parameters="*Parameter"),
    "FactionSpriteSet": _fields("name", "groupIndex", vec4="color"),
    "FactionPlaneSet": _fields("name", "groupIndex", vec4="color"),
    "FactionSpotlightSet": _fields("name", "groupIndex", vec4="coneColor flareColor spriteColor"),
    "Race": _fields("name", vec4="hullPrimaryHeatColor hullReactorHeatColor",
                    booster="Booster", damage="RaceDamage"),
    "RaceDamage": _fields(armorImpactParameters="*Parameter", armorImpactTextures="*Texture",
                          shieldImpactParameters="*Parameter", shieldImpactTextures="*Texture"),
    "Booster": _fields(
        "gradient0ResPath gradient1ResPath shapeAtlasResPath",
        "glowScale haloScaleX haloScaleY lightFlickerAmplitude lightFlickerFrequency lightRadius "
        "lightWarpRadius shapeAtlasCount shapeAtlasHeight symHaloScale",
        "volumetric",
        vec4="glowColor haloColor lightColor lightWarpColor trailColor trailSize warpGlowColor warpHalpColor",
        shape0="BoosterShape", shape1="BoosterShape", warpShape0="BoosterShape", warpShape1="BoosterShape"),
    "BoosterShape": _fields(words="noiseFunction noiseSpeed",
                            vec4="color noiseAmplitureEnd noiseAmplitureStart noiseFrequency"),
    "Generic": _fields(
        "resPathDefaultAlliance resPathDefaultCorp resPathDefaultCeo areaShaderLocation "
        "decalShaderLocation shaderPrefixAnimated shaderPrefix",
        materialPrefixes="*GenericString", patternMaterialPrefixes="*GenericString",
        areaShaders="*GenericShader", decalShaders="*GenericDecalShader|GenericShader",
        damage="GenericDamage", hullDamage="GenericHullDamage", swarm="GenericSwarm",
        bannerShader="@GenericShader", genericWreckMaterial="AreaMaterial", variants="*GenericVariant",
        hullCategories="*GenericString", visibilityGroups="*VisibilityGroup|GenericString"),
    "GenericString": _fields("str"),
    "VisibilityGroup": _fields("name description"),
    "GenericShader": _fields(
        "shader transparencyTextureName", flags="doGenerateDepthArea",
        defaultParameters="*Parameter", defaultTextures="*Texture", parameters="*GenericString"),
    "GenericDecalShader": _fields("shader", defaultTextures="*Texture", parameters="*GenericString",
                                 parentTextures="*GenericString"),
    "GenericVariant": _fields("name", flags="isTransparent", hullArea="HullArea"),
    "GenericDamage": _fields(
        "armorShader shieldGeometryResFilePath shieldShaderEllipsoid shieldShaderHull",
        "armorParticleAngle armorParticleDrag armorParticleRate armorParticleTextureIndex "
        "armorParticleTurbulenceAmplitude armorParticleTurbulenceFrequency armorParticleVelocityStretchRotation "
        "flickerPerlinAlpha flickerPerlinBeta flickerPerlinN flickerPerlinSpeed",
        vec2="armorParticleMinMaxLifeTime armorParticleMinMaxSpeed",
        vec4="armorParticleColor0 armorParticleColor1 armorParticleColor2 armorParticleColor3 armorParticleSizes"),
    "GenericHullDamage": _fields(
        words="hullParticleAngle hullParticleColorMidpoint hullParticleDrag hullParticleRate "
              "hullParticleTextureIndex hullParticleTurbulenceAmplitude hullParticleTurbulenceFrequency",
        vec2="hullParticleMinMaxLifeTime hullParticleMinMaxSpeed",
        vec4="hullParticleColor0 hullParticleColor1 hullParticleColor2 hullParticleSizes"),
    "GenericSwarm": _fields(
        words="formationDistance maxDeceleration maxDistance0 separationDistance wanderDistance wanderRadius "
              "wanderFluctuation weightAlign weightAnchor weightCohesion weightDeceleration weightFormation weightSeparation"),
}


class _Reader:
    def __init__(self, data):
        if not isinstance(data, bytes) or len(data) > 8 * 1024 * 1024:
            raise ValueError("invalid BLACK data or file too large")
        self.data = data
        self.pos = 0
        self.end = len(data)
        self.refs = {}
        self.budget = _MAX_OBJECTS

    def take(self, size):
        start = self.pos
        if size > self.end - start:
            raise ValueError(f"truncated BLACK field at {start}")
        self.pos += size
        return start

    def u32(self):
        return struct.unpack_from("<I", self.data, self.take(4))[0]

    def u16(self):
        return struct.unpack_from("<H", self.data, self.take(2))[0]

    def table(self, encoding):
        size = self.u32()
        if size < 2:
            raise ValueError("invalid BLACK table size")
        count = self.u16()
        start = self.take(size - 2)
        decoded = self.data[start:self.pos].decode(encoding)
        values = decoded.split("\0", count)
        if len(values) != count + 1 or values.pop() or any(len(v) > 4096 for v in values):
            raise ValueError("invalid BLACK string count or terminator")
        return values

    def string(self, wide=False):
        table = self.wide if wide else self.strings
        index = self.u16()
        if index >= len(table):
            raise ValueError(f"invalid string reference at {self.pos - 2}")
        return table[index]

    def value(self, kind):
        if isinstance(kind, int):
            self.take(kind)
        elif kind == "str" or kind == "wide":
            return self.string(kind == "wide")
        elif kind == "word":
            return self.u32()
        elif kind == "bool":
            value = self.data[self.take(1)]
            if value > 1:
                raise ValueError("invalid BLACK boolean")
            return bool(value)
        elif kind in ("indices", "instances", "bytes"):
            # Typed buffers have count + stride. A LOD buffer has a byte size.
            size = self.u32()
            if kind != "bytes":
                stride = self.u16()
                if stride != (44 if kind == "instances" else 4):
                    raise ValueError(f"unsupported {kind} stride")
                size *= stride
            if size % 4:
                raise ValueError("unaligned decal indices")
            self.take(size)
        elif kind.startswith("*"):
            count = self.u32()
            if count > min(self.budget, (self.end - self.pos) // 4):
                raise ValueError("invalid BLACK list length")
            # Repeated instances do not add a binding. Consume every reference
            # but keep a shared subtree only once per list to bound traversal.
            items = {}
            for _ in range(count):
                item = self.object(kind[1:])
                items[id(item)] = item
            return list(items.values())
        else:
            return self.object(kind)

    def object(self, kind):
        # The allowed schema is acyclic. IDs are sequential and only completed
        # objects of the expected class may be reused by a four-byte reference.
        self.budget -= 1
        if self.budget < 0:
            raise ValueError("BLACK object limit exceeded")
        inline = kind.startswith("@")
        if inline:
            kind = kind[1:]
        else:
            oid = self.u32()
            if oid in self.refs:
                previous, obj = self.refs[oid]
                if previous not in kind.split("|") or obj is None:
                    raise ValueError("invalid BLACK back-reference")
                return obj
            if oid != len(self.refs) + 1:
                raise ValueError("invalid BLACK object ID")
            self.refs[oid] = (kind, None)

        size = self.u32()
        parent = self.end
        if size < 2 or size > parent - self.pos:
            raise ValueError(f"invalid {kind} object length")
        self.end = self.pos + size
        # Select historical variants and mixed list members by class tag only.
        # Never retry a different schema on a failed field read.
        tag = self.string()
        if tag not in ("EveSOFData" + choice for choice in kind.split("|")):
            raise ValueError(f"expected {kind} object")
        kind = tag[len("EveSOFData"):]
        fields = _SCHEMA[kind]
        obj = {}
        while self.pos < self.end:
            key = self.string()
            if key not in fields or key in obj:
                raise ValueError(f"unsupported or duplicate {kind} field {key[:64]!r} at {self.pos - 2}")
            obj[key] = self.value(fields[key])
        self.end = parent
        if not inline:
            self.refs[oid] = (kind, obj)
        return obj

    def parse(self, kind):
        if self.u32() != 0xB1ACF11E or self.u32() != 1:
            raise ValueError("unsupported BLACK magic or version")
        self.strings = self.table("utf-8")
        self.wide = self.table("utf-16-le")
        root = self.object(kind)
        if self.pos != self.end:
            raise ValueError("trailing BLACK data")
        return root


# Only these area and logo IDs are matched to named sections. Never traverse
# the entire faction palette or infer a decal's role from its display name.
_AREAS = ("Primary", "Glass", "Sails", "Reactor", "Darkhull")
_LOGOS = ("Primary", "Secondary", "Tertiary", "Marking_01", "Marking_02")


def _area_material(area, palette):
    """Resolve only the verified prefix of the wire enum. Area fields are sparse."""
    index = area.get("areaType", 0)
    if index >= len(_AREAS):
        return None
    section = _AREAS[index]
    if section != "Darkhull":
        return palette.get(section, {})

    # Legacy area_darkhull pairs establish this enum member. Newer hulls
    # also reuse it for meshes with arbitrary names. For those, require the
    # complete ordered prefix and a real slot on the matching AreaMaterial.
    # Never index the raw field list: omitted sections shift later entries.
    local = palette.get(section)
    if local is None:
        return None
    if "darkhull" in area.get("name", "").lower().split("_"):
        return local
    if tuple(palette)[:len(_AREAS)] == _AREAS and any(
            local.get(f"material{slot}") for slot in range(1, 5)):
        return local
    return None


_SET_FIELDS = {
    "sofFactionName", "sofRaceHint", "resPathInsert", "sofPatternName",
    "custommaterial1", "custommaterial2", "colorHull", "colorPrimary",
    "colorSecondary", "colorWindow",
}


def _overrides(dna, warnings):
    """Resolve the caller's default graphic material set, never a SKIN catalog."""
    set_id = dna.get("materialSetID")
    supplied = dna.get("materials")
    if set_id is None:
        return {}, {}
    if type(set_id) is not int or set_id < 1:
        warnings.append("Invalid default materialSetID")
        return None, {}
    if isinstance(supplied, (list, tuple)) and 1 <= len(supplied) <= 4:
        supplied = dict(enumerate(supplied, 1))
    if not isinstance(supplied, dict) or not supplied or len(supplied) > 4 + len(_SET_FIELDS):
        warnings.append("Missing or unsupported default materialSetID mapping")
        return None, {}
    result = {}
    for key, value in supplied.items():
        if key in _SET_FIELDS:
            continue
        match = re.fullmatch(r"(?:material)?([1-4])", str(key), re.I)
        if not match or int(match[1]) in result:
            warnings.append("Unsupported or duplicate default material slot")
            return None, {}
        if value not in (None, "") and (not isinstance(value, str) or not _NAME.fullmatch(value)):
            warnings.append("Invalid default material name")
            return None, {}
        result[int(match[1])] = value
    if not any(supplied.values()):
        warnings.append("Unresolved default materialSetID")
        return None, {}
    return result, supplied


def collect_sof(dna: dict, read_resource) -> dict:
    """Return assets, warnings and completeness for one build's default DNA.

    read_resource(path) must return verified, decompressed bytes or raise.
    A materialSetID needs its resolved mesh slots in materials (1-based
    material1..material4 mapping or positional list with empty placeholders).
    Without an explicit default set ID, no supplied SKIN overrides are used.
    Completeness covers direct bindings only. Shader fallbacks, FX, damage,
    boosters, optional patterns/SKINs and inferred path substitutions are out
    of scope. No geometry or texture file is opened.
    """
    assets = {}
    warnings = []

    def definition(role, name=None):
        if role == "generic":
            path = _BASE + "generic.black"
        else:
            if not isinstance(name, str) or not _NAME.fullmatch(name):
                warnings.append(f"Missing or invalid {role} name")
                return {}
            path = f"{_BASE}{role}s/{name.lower()}.black"
        try:
            data = read_resource(path)
        except Exception as exc:
            warnings.append(f"Cannot read {path} ({type(exc).__name__})")
            return {}
        if not isinstance(data, bytes):
            warnings.append(f"Expected BLACK bytes for {path}")
            return {}
        assets[path] = role
        try:
            obj = _Reader(data).parse(role.title())
            if name and obj.get("name", name).lower() != name.lower():
                raise ValueError(f"{role} name mismatch")
            if not obj:
                raise ValueError(f"empty {role} definition")
            return obj
        except ValueError as exc:
            warnings.append(f"Cannot parse {path} ({exc})")
            return {}

    def bind(path, evidence):
        if isinstance(path, str) and len(path) <= 1024:
            path = path.lower()
            # Some BLACK files mix separators after a valid resource prefix.
            # Check every segment after conversion, including newly exposed '..'.
            if path.startswith("res:/"):
                path = path.replace("\\", "/")
            if (_PATH.fullmatch(path)
                    and all(part not in ("", ".", "..") for part in path[5:].split("/"))):
                assets.setdefault(path, evidence)
                return
        warnings.append(f"Missing or invalid resource path for {evidence}")

    def textures(obj, prefix, slots=False):
        for texture in obj.get("textures", ()):
            slot = texture.get("name")
            if not slot or not _NAME.fullmatch(slot):
                warnings.append(f"Missing or invalid texture slot in {prefix}")
                continue
            bind(texture.get("resFilePath"), f"{prefix}.{slot}" if slots else prefix)

    overrides, selected = _overrides(dna, warnings)
    hull = definition("hull", dna.get("hull"))
    faction = definition("faction", selected.get("sofFactionName") or dna.get("faction"))
    definition("race", dna.get("race"))
    definition("generic")

    groups = {entry.get("str") for entry in
              faction.get("visibilityGroupSet", {}).get("visibilityGroups", ())}

    def visible(item):
        group = item.get("visibilityGroup")
        return not group or group in groups

    if hull:
        bind(hull.get("geometryResFilePath"), "hull.geometry")
        if hull.get("modelRotationCurvePath"):
            bind(hull["modelRotationCurvePath"], "hull.modelRotationCurve")

    palette = faction.get("areaTypes", {})
    primary = palette.get("Primary", {})
    materials = set()
    pattern_name = selected.get("sofPatternName")
    if pattern_name and hull:
        pattern = definition("pattern", pattern_name)
        matches = [p for p in pattern.get("projections", ())
                   if p.get("name", "").lower() == dna["hull"].lower()]
        if len(matches) != 1:
            warnings.append("No unique default pattern projection for hull")
        else:
            for i in (1, 2):
                layer = pattern.get(f"layer{i}")
                if not layer or f"transformLayer{i}" not in matches[0]:
                    continue
                bind(layer.get("textureResFilePath"), f"pattern.layer{i}")
                source = layer.get("materialSource", 0)
                if source in (4, 5):
                    custom = selected.get(f"custommaterial{source - 3}")
                    if isinstance(custom, str) and _NAME.fullmatch(custom):
                        materials.add(custom.lower())
                    else:
                        warnings.append("Unresolved default pattern material")
                elif source > 5:
                    warnings.append("Unsupported default pattern material source")
    elif selected.get("custommaterial1") or selected.get("custommaterial2"):
        warnings.append("Default pattern material without a confirmed projection")
    elif ("defaultPattern" in hull or "defaultPattern" in faction
          or "defaultPatternLayer1MaterialName" in faction):
        # The legacy embedded default is split across this hull and faction.
        # Neither half selects a standalone pattern from the SKIN catalog.
        projection = hull.get("defaultPattern", {})
        layer = faction.get("defaultPattern", {})
        material = faction.get("defaultPatternLayer1MaterialName", "")
        if (overrides is None or not hull or not projection.get("transformLayer1")
                or "transformLayer2" in projection
                or projection.get("name", dna["hull"]).lower() != dna["hull"].lower()
                or layer.get("textureName") != "PatternMask1Map"
                or all(layer.get(f"isTargetMtl{i}") is False for i in range(1, 5))):
            warnings.append("Unconfirmed embedded default pattern projection")
        elif layer.get("materialSource") != 4 or not _NAME.fullmatch(material):
            warnings.append("Unresolved embedded default pattern material")
        else:
            bind(layer.get("textureResFilePath"), "pattern.layer1")
            materials.add(material.lower())
    for group in ("opaque", "transparent"):
        for area in hull.get(group + "Areas", ()):
            if not visible(area):
                continue
            textures(area, f"hull.{group}", slots=True)
            local = _area_material(area, palette)
            if local is None:
                warnings.append(f"Unsupported hull area type {area['areaType']}")
                continue
            for slot in range(1, 5):
                # blockedMaterials blocks a DNA override, not the base material.
                blocked = area.get("blockedMaterials", 0) & (1 << (slot - 1))
                if overrides is None and not blocked:
                    continue
                key = f"material{slot}"
                value = None if blocked else overrides.get(slot)
                value = value or local.get(key) or primary.get(key)
                if value:
                    materials.add(value.lower())
    # Structures can bind separate meshes. Older definitions name an external
    # placement buffer, newer ones store the transforms in the object itself.
    for mesh in hull.get("instancedMeshes", ()):
        bind(mesh.get("geometryResPath"), "hull.instance.geometry")
        if mesh.get("instanceGeometryResPath"):
            bind(mesh["instanceGeometryResPath"], "hull.instance.placements")
        textures(mesh, "hull.instance", slots=True)

    for name in sorted(materials):
        textures(definition("material", name), "material")

    # Legacy hull decals carry texture slots themselves. Faction groups are
    # explicit and only supply missing slots. An absent group is not group 0.
    # Counters and other special usages depend on runtime state.
    decal_groups = {d["groupIndex"]: d for d in faction.get("decals", ()) if "groupIndex" in d}
    for decal in hull.get("hullDecals", ()):
        if decal.get("usage"):
            continue
        overlay = decal_groups.get(decal.get("groupIndex"))
        if overlay and not overlay.get("isVisible"):
            continue
        if not (decal.get("shader") or (overlay and overlay.get("shader"))):
            continue
        textures(decal, "hull.decal")
        if overlay:
            bound = {t.get("name") for t in decal.get("textures", ())}
            missing = [t for t in overlay.get("textures", ()) if t.get("name") not in bound]
            textures({"textures": missing}, "faction.decal")

    logos = set()
    for decals in hull.get("decalSets", ()):
        if visible(decals):
            for item in decals.get("items", ()):
                if item.get("usage") == 6 and visible(item):
                    logos.add(item.get("logoType", 0))
    for logo_id in sorted(logos):
        if logo_id >= len(_LOGOS):
            warnings.append(f"Unsupported hull logo type {logo_id}")
            continue
        logo = faction.get("logoSet", {}).get(_LOGOS[logo_id], {})
        textures(logo, "faction.logo")

    return {"assets": assets, "warnings": list(dict.fromkeys(warnings)), "complete": not warnings}
