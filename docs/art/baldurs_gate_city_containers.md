# Baldur's Gate city containers

The city has 731 ARE container records across 212 areas. A little-endian word at offset
`0x24` in each container record identifies the kind of object players can search.
The map uses that field to choose its artwork. The ARE name, position, contents,
lock, trap, owner and script keep their original independent mappings.
[IESDP ARE V1.0 container table](https://gibberlings3.github.io/iesdp/file_formats/ie_formats/are_v1.htm#formAREAV1_0_Containers)

| ARE type | City records | Artwork |
| --- | ---: | --- |
| Bag | 31 | Tied canvas sack |
| Chest | 92 | Existing chest artwork |
| Drawer | 139 | Three-drawer cabinet with iron pulls |
| Pile | 1 | Loose travel gear |
| Table | 114 | Wooden trestle table |
| Shelf | 148 | Open shelving |
| Nonvisible | 7 | Transparent pixel. The player's movement can still reach the interaction. |
| Spellbook | 1 | Open illustrated volume |
| Body | 7 | Existing shrouded body sprite |
| Barrel | 138 | Coopered oak barrel |
| Crate | 53 | Braced shipping crate |

The generated sprites depict original designs for this engine. Their materials, colors and camera angle
are visual choices. Books, cups and other painted details belong to the sprite. A container awards only
its serialized inventory. Nonvisible records use a fully transparent texture so they have no chest silhouette.
On the first verified load of an older save, the city upgrades the previous chest sprite on matching source
slots. This keeps the saved object, its contents and its lock and trap state.

The auditor verifies SHA-256 fingerprints of installed BG1EE base archives and matches every container's
ordered name and source position. The international original BG1 1.1.4315 patch provides four of the 212
areas. AR0109, AR0111, AR0145 and AR0146 contribute six matching names and types. The second container in
AR0109 has a different position in the two editions. Original city-wide parity still requires additional
evidence. To reproduce the recorded comparison, provide the base install and the extracted patch's
`Language_Independant/Override` directory.

```sh
python scripts/audit_baldurs_gate_city_containers.py --game-root "<BG1EE directory>" --classic-override "<patch Override>" --check
python scripts/build_baldurs_gate_city.py --check
```
