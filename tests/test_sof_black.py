"""Offline BLACK fixtures. The writer uses explicit wire types, independent of the reader."""
import struct
import unittest

from sof_black import collect_sof


BASE = "res:/dx9/model/spaceobjectfactory/"
DNA = dict(hull="Frigate", faction="Navy", race="Race", materialSetID=None)
HULL = BASE + "hulls/frigate.black"
FACTION = BASE + "factions/navy.black"
RACE = BASE + "races/race.black"
GENERIC = BASE + "generic.black"


def u32(n):
    return struct.pack("<I", n)


def block(data):
    return u32(len(data)) + data


def black(kind, *, wide=(), **fields):
    strings = ["res:/unused/skin.dds"]
    sequence = 0

    def string(value):
        if value not in strings:
            strings.append(value)
        return struct.pack("<H", strings.index(value))

    def encode(value):
        nonlocal sequence
        if isinstance(value, bytes):
            return value
        if isinstance(value, int):
            return u32(value)
        if isinstance(value, str):
            return string(value)
        if isinstance(value, list):
            return u32(len(value)) + b"".join(map(encode, value))
        name, attrs = value
        prefix = b""
        if not name.startswith("@"):
            sequence += 1
            prefix = u32(sequence)
        body = string("EveSOFData" + name.lstrip("@"))
        for key, item in attrs.items():
            body += string(key) + encode(item)
        return prefix + block(body)

    def table(items, encoding):
        return block(struct.pack("<H", len(items)) +
                     "".join(s + "\0" for s in items).encode(encoding))

    root = encode((kind, fields))
    return u32(0xB1ACF11E) + u32(1) + table(strings, "utf8") + table(wide, "utf-16-le") + root


def texture(name, file):
    return "Texture", dict(name=name, resFilePath="res:/Test/" + file + ".dds")


def area(**fields):
    return "HullArea", fields


def material(name):
    return BASE + "materials/" + name + ".black"


def sample():
    active = ("HullDecalSetItem", dict(usage=6, indexBuffer=u32(3) + b"\x04\0" + bytes(12)))
    holiday = ("HullDecalSetItem", dict(usage=6, logoType=1))
    return {
        HULL: black(
            "Hull", name="Frigate", geometryResFilePath="RES:/TEST/Ship.gr2",
            opaqueAreas=[area(textures=[texture("NoMap", "Normal"), texture("ArMap", "Ar"),
                                        texture("PmdgMap", "Mask")])],
            additiveAreas=[area(textures=[texture("FX", "Flash")])],
            decalSets=[("HullDecalSet", dict(items=[active])),
                       ("HullDecalSet", dict(visibilityGroup="holiday", items=[holiday]))]),
        FACTION: black(
            "Faction", name="navy", resPathInsert="unused",
            areaTypes=("Area", dict(Primary=("AreaMaterial", dict(material1="Steel", material2="Gold")),
                                    Sails=("AreaMaterial", dict(material1="Canvas")))),
            logoSet=("LogoSet", dict(Primary=("Logo", dict(textures=[texture("Logo", "Navy")])),
                                     Secondary=("Logo", dict(textures=[texture("Logo", "Holiday")]))))),
        RACE: black("Race", name="race", damage=("RaceDamage", dict(
            armorImpactTextures=[texture("Impact", "Damage")]))),
        GENERIC: black("Generic", bannerShader=("@GenericShader", dict(
            defaultTextures=[texture("PatternMask1Map", "Fallback")]))),
        material("steel"): black("Material", name="steel"),
        material("gold"): black("Material", name="gold"),
        material("silver"): black("Material", name="silver", textures=[texture("Detail", "Silver")]),
    }


class TestCollectSOF(unittest.TestCase):
    def setUp(self):
        self.files = sample()
        self.calls = []

    def collect(self, **changes):
        def read(path):
            self.calls.append(path)
            return self.files[path]
        return collect_sof(dict(DNA, **changes), read)

    def test_only_direct_bindings(self):
        result = self.collect()
        self.assertEqual(result["warnings"], [])
        self.assertTrue(result["complete"])
        self.assertEqual(result["assets"], {
            HULL: "hull", FACTION: "faction", RACE: "race", GENERIC: "generic",
            material("steel"): "material", material("gold"): "material",
            "res:/test/ship.gr2": "hull.geometry", "res:/test/normal.dds": "hull.opaque.NoMap",
            "res:/test/ar.dds": "hull.opaque.ArMap", "res:/test/mask.dds": "hull.opaque.PmdgMap",
            "res:/test/navy.dds": "faction.logo",
        })
        self.assertCountEqual(self.calls, [HULL, FACTION, RACE, GENERIC, material("steel"), material("gold")])

    def test_generic_visibility_group_wire_variants(self):
        for entry, valid in (
            (("GenericString", dict(str="ambulance")), True),
            (("VisibilityGroup", dict(name="event", description="holiday")), True),
            (("GenericString", dict(name="event")), False),
            (("VisibilityGroup", dict(str="event")), False),
            (("GenericString", dict(str=b"\xff\xff")), False),
            (("Texture", dict(name="event")), False),
        ):
            with self.subTest(entry=entry):
                self.files[GENERIC] = black("Generic", visibilityGroups=[entry, u32(2)])
                self.assertEqual(self.collect()["complete"], valid)
        # The faction list has its own schema, even when the field name matches.
        self.files[GENERIC] = sample()[GENERIC]
        self.files[FACTION] = black("Faction", visibilityGroupSet=("FactionVisibilityGroupSet", dict(
            visibilityGroups=[("VisibilityGroup", dict(name="event"))])))
        self.assertFalse(self.collect()["complete"])

    def test_mixed_light_set_checks_each_class_and_reference(self):
        spot = dict(name="01", position=bytes(12), boneIndex=2, rotation=bytes(16),
                    lightColor=18, radius=500, innerRadius=500, innerAngle=5, outerAngle=10, brightness=10)
        point = ("HullLightSetItem", dict(name="01b", lightColor=20))
        for entry, valid in (
            (("HullLightSetSpotLight", spot), True),
            (("HullLightSetSpotLight", dict(spot, rotation=bytes(12))), False),
            (("HullLightSetSpotLight", dict(spot, outerAngle=b"\1")), False),
            (("HullLightSetItem", spot), False),
            (("SpotLightAttachment", dict(intensity=1)), False),
            (u32(1), False),
        ):
            with self.subTest(entry=entry):
                self.files[HULL] = black(
                    "Hull", geometryResFilePath="res:/ship.gr2",
                    lightSets=[("HullLightSet", dict(items=[entry, point, u32(3), u32(4)]))])
                result = self.collect()
                self.assertEqual(result["complete"], valid, result)
                self.assertEqual("res:/ship.gr2" in result["assets"], valid)

    def test_modern_tables_lod_and_visibility(self):
        self.files[HULL] = black(
            "Hull", wide=["発動機"], sof6=b"\x01", geometryResFilePath="res:/modern.gr2",
            soundEmitters=[("HullSoundEmitter", dict(prefix=b"\0\0"))],
            opaqueAreas=[area(textures=[texture("NormalMap", "N")])],
            decalSets=[("HullDecalSet", dict(visibilityGroup="holiday", items=[
                ("HullDecalSetItem", dict(usage=6, logoType=1, indexBuffers=[
                    ("DecalIndexBuffer", dict(indexBuffer=block(bytes(12))))]))]))])
        self.files[FACTION] = black(
            "Faction", visibilityGroupSet=("FactionVisibilityGroupSet", dict(
                visibilityGroups=[("GenericString", dict(str="holiday"))])),
            logoSet=("LogoSet", dict(Secondary=("Logo", dict(textures=[texture("Logo", "Holiday")])))))
        result = self.collect()
        self.assertTrue(result["complete"], result)
        self.assertEqual(result["assets"]["res:/test/n.dds"], "hull.opaque.NormalMap")
        self.assertEqual(result["assets"]["res:/test/holiday.dds"], "faction.logo")

    def test_material_set_slots_and_blocked_mask(self):
        result = self.collect(materialSetID=7, materials=["Silver", None])
        self.assertTrue(result["complete"], result)
        self.assertIn(material("silver"), result["assets"])
        self.assertIn("res:/test/silver.dds", result["assets"])
        self.assertNotIn(material("steel"), self.calls)
        self.files[HULL] = black("Hull", geometryResFilePath="res:/h.gr2",
                                 opaqueAreas=[area(blockedMaterials=1)])
        result = self.collect(materialSetID=7, materials={"material1": "Silver"})
        self.assertTrue(result["complete"], result)
        self.assertIn(material("steel"), result["assets"])
        self.assertNotIn(material("silver"), result["assets"])

    def test_legacy_decal_glow_word_before_parameter_list(self):
        params = [("Parameter", dict(name=f"p{i}", value=bytes(16))) for i in range(4)]
        for raw in (u32(12), u32(0), bytes(3), bytes(5)):
            with self.subTest(raw=raw):
                decal = ("HullDecal", dict(shader="decal", boneIndex=1, glowColorType=raw,
                                           parameters=params, textures=[texture("GlowMap", "Glow")],
                                           indexBuffer=u32(3) + b"\x04\0" + bytes(12)))
                self.files[HULL] = black("Hull", geometryResFilePath="res:/ship.gr2", hullDecals=[decal])
                result = self.collect()
                self.assertEqual(result["complete"], len(raw) == 4, result)
                self.assertEqual("res:/test/glow.dds" in result["assets"], len(raw) == 4)
                self.assertEqual("res:/ship.gr2" in result["assets"], len(raw) == 4)

    def test_legacy_classes_and_decal_group_zero(self):
        self.files[GENERIC] = black("Generic", decalShaders=[("GenericShader", dict(shader="a"))])
        self.files[RACE] = black("Race", booster=("Booster", dict(volumetric=b"\1")),
                                 hullPrimaryHeatColor=bytes(16), hullReactorHeatColor=bytes(16))
        self.files[FACTION] = black(
            "Faction", areas=[("FactionHullArea", dict(name="hull", parameters=[]))],
            areaTypes=("Area", dict(Primary=("AreaMaterial", dict(generalGlowColor=bytes(16))))),
            colorSet=("FactionColorSet", dict(TEMP_Haze=bytes(16), Reactor2=bytes(16))),
            decals=[("FactionDecal", dict(groupIndex=0, isVisible=b"\1", shader="a",
                                           textures=[texture("Face", "Logo"), texture("N", "Unused")])),
                    ("FactionDecal", dict(groupIndex=1, isVisible=b"\0"))])
        self.files[HULL] = black(
            "Hull", geometryResFilePath="res:/old.gr2",
            spriteSets=[("HullSpriteSet", dict(items=[("HullSpriteSetItem", dict(groupIndex=1))]))],
            hullDecals=[("HullDecal", dict(groupIndex=0, textures=[texture("N", "Normal")])),
                        ("HullDecal", dict(groupIndex=1, shader="a", textures=[texture("X", "Hidden")])),
                        ("HullDecal", dict(shader="counter", usage=1, textures=[texture("X", "Counter")]))])
        result = self.collect()
        self.assertTrue(result["complete"], result)
        self.assertEqual({p for p in result["assets"] if p.endswith(".dds")},
                         {"res:/test/logo.dds", "res:/test/normal.dds"})

    def test_structure_external_and_embedded_instances(self):
        for attrs, valid in [
            (dict(instanceGeometryResPath="res:/p.gr2"), True),
            (dict(instances=u32(2) + struct.pack("<H", 44) + bytes(88)), True),
            (dict(instances=u32(1) + struct.pack("<H", 4) + bytes(4)), False),
            (dict(instances=u32(2) + struct.pack("<H", 44) + bytes(44)), False),
        ]:
            with self.subTest(fields=attrs.keys(), valid=valid):
                mesh = dict(geometryResPath="res:/tower.gr2", lowestLodVisible=2,
                            textures=[texture("NormalMap", "Concrete")], **attrs)
                self.files[HULL] = black(
                    "Hull", buildClass=1, geometryResFilePath="res:/station.gr2",
                    spriteLineSets=[("HullSpriteLineSet", dict(items=[
                        ("HullSpriteLineSetItem", dict(spacing=1, blinkPhaseShift=2))]))],
                    instancedMeshes=[("InstancedMesh", mesh)])
                result = self.collect()
                self.assertEqual(result["complete"], valid, result)
                self.assertEqual("res:/tower.gr2" in result["assets"], valid)
                self.assertEqual("res:/test/concrete.dds" in result["assets"], valid)
                self.assertEqual("res:/p.gr2" in result["assets"], "instanceGeometryResPath" in attrs)

    def test_booster_wire_types_and_rotation_curve(self):
        vector = struct.pack("<4f", 1, 1, 1, 1)
        for trail, functionality, valid in (
                (b"\0", vector, True), (b"\1", vector, True),
                (b"\2", vector, False), (b"\1", vector[:-1], False)):
            with self.subTest(trail=trail, size=len(functionality)):
                item = ("HullBoosterItem", dict(transform=bytes(64), functionality=functionality,
                                               atlasIndex0=2, atlasIndex1=2, hasTrail=trail))
                self.files[HULL] = black("Hull", geometryResFilePath="res:/ship.gr2",
                                         booster=("HullBooster", dict(items=[item])),
                                         modelRotationCurvePath="res:/turn.red")
                result = self.collect()
                self.assertEqual(result["complete"], valid, result)
                self.assertEqual("res:/turn.red" in result["assets"], valid)

    def test_dynamic_bounds_flag_before_area_list(self):
        for flag in (b"\0", b"\1", b"\2", b"\1\0\0\0"):
            self.files[HULL] = black("Hull", enableDynamicBoundingSphere=flag,
                                     opaqueAreas=[area(textures=[texture("NoMap", "Normal")])],
                                     geometryResFilePath="res:/ship.gr2")
            result = self.collect()
            self.assertEqual(result["complete"], flag in (b"\0", b"\1"))
            self.assertEqual("res:/test/normal.dds" in result["assets"], result["complete"])

    def test_legacy_child_haze_and_animation_boundaries(self):
        haze = ("HullHazeSetItem", dict(hazeFalloff=struct.pack("<f", 5), boosterGainInfluence=b"\1"))
        child = ("HullChild", dict(translation=bytes(12), scaling=bytes(12)))
        for size in (15, 16, 17):
            animation = ("HullAnimation", dict(name="SiegeLoop", startRotationValue=bytes(16),
                                               endRotationValue=bytes(size), startRotationTime=0,
                                               endRotationTime=1, id=1, startRate=0, endRate=10))
            self.files[HULL] = black("Hull", children=[child], animations=[animation],
                                     hazeSets=[("HullHazeSet", dict(items=[haze]))],
                                     geometryResFilePath="res:/ship.gr2")
            self.assertEqual(self.collect()["complete"], size == 16)

    def test_darkhull_requires_matching_area_id_name_and_palette(self):
        for number, name, palette, valid in ((4, "area_darkhull", True, True),
                                             (4, "area_darkhull", False, False),
                                             (4, "area_hull", True, False),
                                             (5, "area_darkhull", True, False)):
            self.files[HULL] = black("Hull", geometryResFilePath="res:/ship.gr2",
                                     opaqueAreas=[area(areaType=number, name=name)])
            section = dict(Darkhull=("AreaMaterial", dict(material1="silver"))) if palette else {}
            self.files[FACTION] = black("Faction", areaTypes=("Area", section))
            result = self.collect()
            self.assertEqual(result["complete"], valid, result)
            self.assertEqual(material("silver") in result["assets"], valid)

    def test_darkhull_alias_requires_verified_prefix_and_material_slot(self):
        primary = ("AreaMaterial", dict(material1="steel", material2="gold"))
        empty = ("AreaMaterial", {})
        dark = ("AreaMaterial", dict(material1="silver"))
        prefix = dict(Primary=primary, Glass=empty, Sails=empty, Reactor=empty)
        palette = dict(prefix, Darkhull=dark, Rock=empty, Monument=empty,
                       Ornament=dark, SimplePrimary=dark)
        for number, name, sections, valid in (
            (4, "area_shared_tech", palette, True),
            (4, "area_Darkhull", dict(Darkhull=dark), True),
            (4, "tech_darkhull_m4", dict(Darkhull=dark), True),
            (4, "area_shared_tech", dict(Primary=primary, Darkhull=dark), False),
            (4, "area_shared_tech", dict(Glass=empty, **dict(Primary=primary, Sails=empty,
                                                           Reactor=empty, Darkhull=dark)), False),
            (4, "area_shared_tech", dict(prefix, Darkhull=("AreaMaterial", dict(colorType=15))), False),
            (4, "area_darkhull", dict(prefix, Rock=dark), False),
            (6, "area_fx_engine", palette, False),
            (8, "area_hull_ornament", palette, False),
            (9, "tech_darkhull", palette, False),
        ):
            with self.subTest(number=number, name=name, sections=sections):
                self.files[HULL] = black("Hull", geometryResFilePath="res:/ship.gr2",
                                         opaqueAreas=[area(areaType=number, name=name)])
                self.files[FACTION] = black("Faction", areaTypes=("Area", sections))
                result = self.collect()
                self.assertEqual(result["complete"], valid, result)
                self.assertEqual(material("silver") in result["assets"], valid)
                if valid and "Primary" in sections:
                    self.assertIn(material("gold"), result["assets"])
                    self.assertNotIn(material("steel"), result["assets"])
                if not valid:
                    self.assertIn(f"Unsupported hull area type {number}", result["warnings"])

    def test_booster_light_and_plane_wire_boundaries(self):
        def install(flag=b"\1", bone=u32(3), phase=struct.pack("<f", 0.2), translation=bytes(12)):
            spot = ("SpotLightAttachment", dict(translation=translation, innerAngleMultiplier=1))
            self.files[HULL] = black(
                "Hull", geometryResFilePath="res:/ship.gr2",
                booster=("HullBooster", dict(alwaysOn=flag, items=[("HullBoosterItem", {})])),
                lightSets=[("HullLightSet", dict(items=[
                    ("HullLightSetItem", dict(boneIndex=bone, lightColor=20))]))],
                planeSets=[("HullPlaneSet", dict(items=[
                    ("HullPlaneSetItem", dict(blinkPhase=phase, blinkMode=4))]))],
                spotlightSets=[("HullSpotlightSet", dict(items=[("HullSpotlightSetItem", dict(light=spot))]))])

        for flag in (b"\0", b"\1"):
            install(flag=flag)
            self.assertTrue(self.collect()["complete"])
        for key, size in (("flag", 1), ("bone", 4), ("phase", 4), ("translation", 12)):
            for data in (bytes(size - 1), bytes(size + 1), b"\2"):
                with self.subTest(key=key, data=data):
                    install(**{key: data})
                    result = self.collect()
                    self.assertFalse(result["complete"])
                    self.assertNotIn("res:/ship.gr2", result["assets"])

    def test_modern_lights_and_banner_layouts(self):
        scalar = struct.pack("<f", 1.5)
        point = ("PointLightAttachment", dict(saturation=scalar, intensity=scalar, rotation=bytes(16),
                                               innerScaleMultiplier=scalar, noiseOctaves=2))
        spot = ("SpotLightAttachment", dict(intensity=scalar, innerAngleMultiplier=scalar,
                                             outerAngleMultiplier=scalar, innerScaleMultiplier=scalar,
                                             outerScaleMultiplier=scalar))
        lamp = ("HullLightSetItem", dict(name="strip", position=bytes(12), lightColor=20, radius=scalar,
                                         innerRadius=scalar, brightness=scalar, noiseAmplitude=scalar,
                                         noiseFrequency=scalar))
        angles = dict(angleX=scalar, angleY=scalar, boneIndex=3)
        self.files[HULL] = black(
            "Hull", lightSets=[("HullLightSet", dict(name="lights", visibilityGroup="event", items=[lamp]))],
            spotlightSets=[("HullSpotlightSet", dict(items=[
                ("HullSpotlightSetItem", dict(colorType=36, groupIndex=0, light=spot))]))],
            banners=[("HullBanner", dict(visibilityGroup="event", **angles, lightOverride=("HullBannerLight", {})))],
            bannerSets=[("HullBannerSet", dict(banners=[("HullBannerSetItem", dict(**angles, light=point))]))],
            spriteSets=[("HullSpriteSet", dict(items=[("HullSpriteSetItem", dict(saturation=scalar))]))],
            spriteLineSets=[("HullSpriteLineSet", dict(items=[("HullSpriteLineSetItem", dict(isCircle=b"\1"))]))],
            planeSets=[("HullPlaneSet", dict(items=[
                ("HullPlaneSetItem", dict(saturation=scalar, blinkRate=scalar, blinkMode=4))]))],
            hazeSets=[("HullHazeSet", dict(skinned=b"\1", items=[("HullHazeSetItem", dict(saturation=scalar))]))],
            children=[("HullChild", dict(id=7))],
            childSets=[("HullChildSet", dict(items=[("HullChildSetItem", dict(translation=bytes(12)))]))],
            booster=("HullBooster", dict(items=[("HullBoosterItem", dict(lightScale=scalar))])),
            geometryResFilePath="res:/ship.gr2")
        self.files[FACTION] = black(
            "Faction", colorSet=("FactionColorSet", dict(PrimaryWarpFx=bytes(16), PrimaryDockedFX=bytes(16))),
            areaTypes=("Area", dict(Monument=("AreaMaterial", dict(material1="silver")))))
        result = self.collect()
        self.assertTrue(result["complete"], result)
        self.assertIn("res:/ship.gr2", result["assets"])
        self.assertNotIn(material("silver"), result["assets"])

    def test_new_fields_remain_class_and_width_checked(self):
        for field, kind, attrs in (
            ("spotlightSets", "HullSpotlightSet", dict(items=[
                ("HullSpotlightSetItem", dict(light=("PointLightAttachment", dict(intensity=1))))])),
            ("spotlightSets", "HullSpotlightSet", dict(items=[("HullSpotlightSetItem", dict(colorType=b"\1"))])),
            ("lightSets", "HullLightSet", dict(items=[("HullLightSetItem", dict(lightColor=bytes(16)))])),
            ("hazeSets", "HullHazeSet", dict(skinned=b"\2")),
            ("spriteLineSets", "HullSpriteLineSet", dict(items=[("HullSpriteLineSetItem", dict(isCircle=b"\2"))])),
            ("banners", "HullBanner", dict(angleX=bytes(3))),
            ("banners", "HullBanner", dict(visibilityGroup=b"\xff\xff")),
            ("banners", "HullBanner", dict(saturation=1)),
            ("bannerSets", "HullBannerSet", dict(banners=[
                ("HullBannerSetItem", dict(light=("PointLightAttachment", dict(rotation=bytes(12)))))])),
            ("childSets", "HullChildSet", dict(items=[("HullChildSetItem", dict(translation=bytes(11)))])),
        ):
            with self.subTest(kind=kind, attrs=attrs):
                self.files[HULL] = black("Hull", geometryResFilePath="res:/bad.gr2", **{field: [(kind, attrs)]})
                result = self.collect()
                self.assertFalse(result["complete"])
                self.assertNotIn("res:/bad.gr2", result["assets"])

    def test_spotlight_gain_flag_precedes_group_index(self):
        for flag in (b"\0", b"\1", b"\2"):
            item = ("HullSpotlightSetItem", dict(boosterGainInfluence=flag, groupIndex=9,
                                                 spriteScale=bytes(12)))
            self.files[HULL] = black("Hull", geometryResFilePath="res:/ship.gr2",
                                     spotlightSets=[("HullSpotlightSet", dict(items=[item]))])
            self.assertEqual(self.collect()["complete"], flag != b"\2")

    def test_embedded_layer_requires_both_definitions_and_resolved_material(self):
        transform = ("PatternTransform", dict(position=bytes(12), scaling=bytes(12), rotation=bytes(16)))
        projection = dict(transformLayer1=transform)
        mask = "res:/texture/projection/gradient.dds"
        layer = dict(textureName="PatternMask1Map", textureResFilePath=mask, materialSource=4,
                     projectionTypeU=1, projectionTypeV=1, isTargetMtl1=b"\0", isTargetMtl2=b"\0",
                     isTargetMtl4=b"\0")

        def install(proj=projection, params=layer, name="silver", tag="PatternLayer"):
            self.files[HULL] = black("Hull", geometryResFilePath="res:/ship.gr2",
                                     defaultPattern=("PatternPerHull", proj))
            self.files[FACTION] = black("Faction", defaultPattern=(tag, params),
                                        defaultPatternLayer1MaterialName=name)

        install()
        result = self.collect(materials=dict(sofPatternName="optional"))
        self.assertTrue(result["complete"], result)
        self.assertEqual(result["assets"][mask], "pattern.layer1")
        self.assertIn("res:/test/silver.dds", result["assets"])
        self.assertFalse(any("/patterns/" in p for p in self.calls))
        for key in (FACTION, HULL):
            install()
            self.files[key] = sample()[key]
            result = self.collect()
            self.assertFalse(result["complete"])
            self.assertNotIn(mask, result["assets"])
            self.assertNotIn(material("silver"), result["assets"])
        for kwargs in (dict(proj=dict(transformLayer2=transform)), dict(proj=dict(projection, name="Other")),
                       dict(params=dict(layer, materialSource=5)), dict(params=dict(layer, isTargetMtl3=b"\0")),
                       dict(params=dict(layer, textureName="PatternMask2Map")), dict(name="../silver"),
                       dict(tag="PatternPerHull")):
            with self.subTest(kwargs=kwargs):
                install(**kwargs)
                result = self.collect()
                self.assertFalse(result["complete"])
                self.assertNotIn(mask, result["assets"])
                self.assertNotIn(material("silver"), result["assets"])
        install()
        self.files[BASE + "patterns/stripes.black"] = black(
            "Pattern", name="stripes", layer1=("PatternLayer", dict(textureResFilePath="res:/stripe.dds")),
            projections=[("PatternPerHull", dict(name="Frigate", **projection))])
        result = self.collect(materialSetID=3, materials=dict(sofPatternName="stripes"))
        self.assertTrue(result["complete"], result)
        self.assertIn("res:/stripe.dds", result["assets"])
        self.assertNotIn(mask, result["assets"])
        self.assertNotIn(material("silver"), result["assets"])
        result = self.collect(materialSetID=3)
        self.assertFalse(result["complete"])
        self.assertNotIn(mask, result["assets"])
        del self.files[material("silver")]
        result = self.collect()
        self.assertFalse(result["complete"])
        self.assertIn(mask, result["assets"])
        self.assertTrue(any(material("silver") in w for w in result["warnings"]))

    def test_default_pattern_needs_a_matching_hull_projection(self):
        path = BASE + "patterns/stripes.black"
        fields = dict(sofPatternName="stripes", custommaterial1="silver")
        for hull in ("Other", "Frigate"):
            self.files[path] = black(
                "Pattern", name="stripes",
                layer1=("PatternLayer", dict(materialSource=4, textureResFilePath="res:/stripe.dds")),
                projections=[("PatternPerHull", dict(name=hull, transformLayer1=("PatternTransform", {})))])
            result = self.collect(materialSetID=9, materials=fields)
            self.assertEqual(result["complete"], hull == "Frigate")
            self.assertEqual("res:/stripe.dds" in result["assets"], hull == "Frigate")
            self.assertEqual(material("silver") in result["assets"], hull == "Frigate")
        self.assertNotIn(path, self.collect(materials=fields)["assets"])

    def test_unresolved_set_never_guesses(self):
        for invalid in (None, {}, [None] * 4, {"pattern": "silver"}, ["../other"]):
            result = self.collect(materialSetID=123, materials=invalid)
            self.assertFalse(result["complete"])
            self.assertTrue(result["warnings"])
            self.assertNotIn(material("steel"), result["assets"])
            self.assertNotIn(material("silver"), result["assets"])

    def test_failed_reads_keep_independent_definitions(self):
        del self.files[RACE], self.files[material("gold")]
        self.files[GENERIC] = b"unrecognized format"
        result = self.collect()
        self.assertFalse(result["complete"])
        self.assertEqual(len(result["warnings"]), 3)
        self.assertIn(GENERIC, result["assets"])
        self.assertNotIn(RACE, result["assets"])
        self.assertNotIn(material("gold"), result["assets"])
        self.assertIn("res:/test/ship.gr2", result["assets"])

    def test_mixed_resource_separators_preserve_prefix_and_segment_checks(self):
        tex = ("Texture", dict(name="AlbedoMap", resFilePath=r"res:/dx9\model\Ship_a.dds"))
        self.files[HULL] = black("Hull", geometryResFilePath=r"RES:/dx9\model\ship.gr2",
                                 opaqueAreas=[area(textures=[tex])])
        result = self.collect()
        self.assertTrue(result["complete"], result)
        self.assertEqual(result["assets"]["res:/dx9/model/ship.gr2"], "hull.geometry")
        self.assertEqual(result["assets"]["res:/dx9/model/ship_a.dds"], "hull.opaque.AlbedoMap")
        for path in (r"res:\dx9\ship.gr2", r"res:/dx9\..\ship.gr2", r"res:/dx9\.\ship.gr2",
                     r"res:/dx9\\ship.gr2", r"res:/\host\ship.gr2", r"res:/C:\ship.gr2"):
            with self.subTest(path=path):
                self.files[HULL] = black("Hull", geometryResFilePath=path)
                result = self.collect()
                self.assertFalse(result["complete"])
                self.assertNotIn("hull.geometry", result["assets"].values())

    def test_no_path_traversal(self):
        self.files[HULL] = black("Hull", geometryResFilePath="res:/model/../bad.gr2")
        result = self.collect(faction="../navy")
        self.assertFalse(result["complete"])
        self.assertEqual(set(self.calls), {HULL, GENERIC, RACE})
        self.assertEqual(set(result["assets"]), set(self.calls))

    def test_typed_backward_reference(self):
        # Root 1, first area 2, texture 3. The next area reuses texture 3.
        self.files[HULL] = black("Hull", geometryResFilePath="res:/h.gr2", opaqueAreas=[
            area(textures=[texture("Tint", "C")]), area(textures=[u32(3)])])
        result = self.collect()
        self.assertTrue(result["complete"], result)
        self.assertEqual(result["assets"]["res:/test/c.dds"], "hull.opaque.Tint")

    def test_rejects_malformed_structure_without_leaking_earlier_bindings(self):
        def hull(**fields):
            return black("Hull", geometryResFilePath="res:/unsafe.gr2", **fields)

        valid = hull()
        start = 12 + struct.unpack_from("<I", valid, 8)[0] + 6
        cases = {
            "signature": b"bad!" + valid[4:],
            "version": valid[:4] + u32(2) + valid[8:],
            "size": valid[:8] + u32(0xFFFFFFFF) + valid[12:],
            "count": valid[:12] + b"\xff\xff" + valid[14:],
            "truncated": valid[:-1],
            "extra": valid + b"X",
            "wrong root": black("Race", name="frigate"),
            "wrong name": hull(name="Other"),
            "id": valid[:start] + u32(2) + valid[start + 4:],
            "string": valid[:-2] + b"\xff\xff",
            "duplicate": valid[:start + 4] + block(valid[start + 8:] + valid[-4:]),
            "unknown": hull(unknownField=b"\x01", opaqueAreas=[]),
            "bool": hull(isSkinned=b"\x02"),
            "oversize list": hull(opaqueAreas=u32(0xFFFFFFFF)),
            "oversize child": hull(opaqueAreas=[u32(2) + u32(1024)]),
            "wrong child": hull(opaqueAreas=[texture("Mask", "Bad")]),
            "forward ref": hull(opaqueAreas=[u32(7)]),
            "cycle": hull(opaqueAreas=[u32(1)]),
            "wrong ref": hull(opaqueAreas=[area(), area(textures=[u32(2)])]),
            "wrong field type": hull(opaqueAreas=[area(name=b"\0\0\xff\xff")]),
            "wide": hull(wide=["sound"], soundEmitters=[("HullSoundEmitter", dict(prefix=b"\1\0"))]),
            "bad stride": hull(decalSets=[("HullDecalSet", dict(items=[
                ("HullDecalSetItem", dict(indexBuffer=u32(1) + b"\x02\0\0\0"))]))]),
        }
        for label, bad in cases.items():
            with self.subTest(label=label):
                self.files[HULL] = bad
                result = self.collect()
                self.assertFalse(result["complete"])
                self.assertTrue(result["warnings"])
                self.assertEqual(set(result["assets"]), {HULL, FACTION, RACE, GENERIC})


if __name__ == "__main__":
    unittest.main()
