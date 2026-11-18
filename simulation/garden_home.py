"""Illustrative home shed and nonfunctional charging hardware."""
import xml.etree.ElementTree as ET

HOME_MM = (2350., 1300.)
SECOND_HOME_MM = (2350., 2300.)
FLEET_HOMES_MM = ((2350., 1900.), (2350., 2900.))
STORAGE_POINTS = ((1.98, .61, .32), (2.32, .61, .32), (2.66, .61, .32))
UNLOAD_Y_MM = 1000.


def add_home(world, robots=1):
    shed = ET.SubElement(world, 'body', name='home_shed')

    def box(name, pos, size, color):
        ET.SubElement(shed, 'geom', name=name, type='box', pos=pos, size=size, rgba=color)

    wood, trim = '.48 .30 .16 1', '.73 .55 .32 1'
    center_y, half_y, north = (2.1, 1.47, 3.54) if robots == 2 else (1.3, .67, 1.94)
    box('shed_floor', f'2.35 {center_y} -.025', f'.7 {half_y} .025', '.34 .30 .23 1')
    box('shed_back', f'3.02 {center_y} .62', f'.035 {half_y} .62', wood)
    # Open west entrance; slatted sides and translucent roof keep the robot visible.
    for y in (.66, north):
        for x in (1.69, 3.02):
            box(f'shed_post_{x}_{y}', f'{x} {y} .64', '.04 .04 .64', trim)
        # The south side is an open loading counter, not a rail across the arm path.
        for z in (() if y == .66 else (.18, .38, .58)):
            box(f'shed_rail_{y}_{z}', f'2.35 {y} {z}', '.67 .025 .065', wood)
    box('shed_header', f'1.69 {center_y} 1.19', f'.045 {half_y} .09', trim)
    box('shed_roof', f'2.35 {center_y} 1.31', f'.79 {half_y+.09} .055', '.18 .31 .28 .32')
    box('dock_pad', '2.35 1.3 .004', '.40 .39 .004', '.12 .46 .43 1')
    for y in (.95, 1.65):
        box(f'dock_guide_{y}', f'2.35 {y} .01', '.36 .012 .006', '.43 .95 .78 1')
    box('mock_charger', '2.88 1.3 .38', '.09 .17 .38', '.12 .17 .19 1')
    box('mock_charge_screen', '2.782 1.3 .59', '.01 .11 .075', '.28 .92 .72 1')
    ET.SubElement(shed, 'geom', name='mock_charge_port', type='cylinder',
                  pos='2.77 1.3 .36', size='.055 .018', quat='.70710678 0 .70710678 0', rgba='.8 .88 .9 1')
    ET.SubElement(shed, 'geom', name='mock_charge_cable', type='capsule',
                  fromto='2.76 1.3 .32 2.62 1.3 .035', size='.016', rgba='.07 .09 .1 1')
    if robots == 2:
        box('dock_pad_2', '2.35 2.3 .004', '.40 .39 .004', '.12 .35 .62 1')
        for y in (1.95, 2.65):
            box(f'dock_guide_2_{y}', f'2.35 {y} .01', '.36 .012 .006', '.35 .75 1 1')
        box('mock_charger_2', '2.88 2.3 .38', '.09 .17 .38', '.12 .17 .19 1')
        box('mock_charge_screen_2', '2.782 2.3 .59', '.01 .11 .075', '.35 .75 1 1')
        ET.SubElement(shed, 'geom', name='mock_charge_port_2', type='cylinder',
                      pos='2.77 2.3 .36', size='.055 .018', quat='.70710678 0 .70710678 0', rgba='.8 .88 .9 1')
        ET.SubElement(shed, 'geom', name='mock_charge_cable_2', type='capsule',
                      fromto='2.76 2.3 .32 2.62 2.3 .035', size='.016', rgba='.07 .09 .1 1')
        # Both parked rovers must clear the loading counter and its traffic zone.
        for element in shed:
            if element.attrib.get('name', '').startswith(('dock_', 'mock_')):
                if 'pos' in element.attrib:
                    xyz = [float(v) for v in element.attrib['pos'].split()]
                    xyz[1] += .6
                    element.set('pos', ' '.join(map(str, xyz)))
                if 'fromto' in element.attrib:
                    points = [float(v) for v in element.attrib['fromto'].split()]
                    points[1] += .6
                    points[4] += .6
                    element.set('fromto', ' '.join(map(str, points)))
    for bed, (x, y, z) in enumerate(STORAGE_POINTS):
        color = ('.75 .20 .12 1', '.37 .65 .20 1', '.94 .49 .12 1')[bed]
        box(f'storage_bin_{bed}_floor', f'{x} {y} .25', '.145 .14 .015', '.58 .43 .27 1')
        for dx, dy, sx, sy in ((-.145, 0, .012, .14), (.145, 0, .012, .14), (0, -.14, .145, .012), (0, .14, .145, .012)):
            box(f'storage_bin_{bed}_wall_{dx}_{dy}', f'{x+dx} {y+dy} .285', f'{sx} {sy} .02', color)
        box(f'storage_bin_{bed}_stand', f'{x} {y-.06} .12', '.10 .06 .12', trim)
        ET.SubElement(shed, 'site', name=f'storage_drop_{bed}', pos=f'{x} {y} {z}', size='.005', rgba='0 0 0 0')
