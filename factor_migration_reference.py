"""Acceptance arithmetic only; never imported by A2 business code."""
import math
def reference(data, q):
    units = lambda p: {f'unit-{p:02}-{e}' for e in ('thermal', 'hydro', 'wind', 'solar')}
    mapping = {'area-a': units(1), 'area-b': units(2), 'area-c': units(3), 'region-01': units(1) | units(2) | units(3), **{f'plant-{p:02}': units(p) for p in (1, 2, 3)}}
    districts = {'area-a', 'area-b', 'area-c'} if q['target_id'] == 'region-01' else {q['target_id']}
    selected = [r for r in data['generation_records'] if q['time_start'] <= r['time_start'] < q['time_end']]
    by_key = {(r['unit_id'], r['time_start']): r for r in selected}

    def co2(row):
        return row['co2_kg'] if row['emission_mode'] == 'record' else math.fsum((f['fuel_mass_kg'] * f['carbon_fraction'] * f['oxidation_fraction'] * 44 / 12 for f in data['fuel_records'] if f['unit_id'] == row['unit_id'] and f['time_start'] == row['time_start']))
    local = [r for r in selected if r['unit_id'] in mapping[q['target_id']]]
    energy = math.fsum((r['generation_kwh'] for r in local))
    emissions = math.fsum((co2(r) for r in local))
    result = dict(local_generation_kwh=energy, local_co2_kg=emissions, direct_factor=emissions / energy if energy else None)
    if q['factor_type'] != 'direct':
        flows = [r for r in data['transfer_records'] if q['time_start'] <= r['time_start'] < q['time_end'] and r['target_region_id'] in districts and (r['source_region_id'] not in districts)]
        import_energy = math.fsum((r['energy_kwh'] for r in flows))
        import_co2 = []
        for row in flows:
            if row['energy_kwh'] == 0:
                continue
            source = row['source_region_id']
            h = row['time_start']
            if source == 'external-d':
                factor = next((f['direct_factor_kg_per_kwh'] for f in data['external_factor_records'] if f['time_start'] == h))
            else:
                records = [by_key[u, h] for u in mapping[source]]
                factor = math.fsum((co2(r) for r in records)) / math.fsum((r['generation_kwh'] for r in records))
            import_co2.append(row['energy_kwh'] * factor)
        imported = math.fsum(import_co2)
        result.update(total_import_kwh=import_energy, import_co2_kg=imported, average_factor=(emissions + imported) / (energy + import_energy) if energy + import_energy else None)
    return result
