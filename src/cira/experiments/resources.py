"""Small single-host allocator; unknown processes keep their reservation."""
import json
import subprocess
import time
from ..models import ResourceRequest


def gpu_inventory():
    result = subprocess.run(['nvidia-smi', '--query-gpu=index,name,memory.total,memory.used', '--format=csv,noheader,nounits'],
                            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=5, check=True)
    return {parts[0].strip(): {'name':parts[1].strip(), 'total_mb':int(parts[2]), 'used_mb':int(parts[3])}
            for line in result.stdout.splitlines() if (parts := line.split(','))}


class Resources:
    def __init__(self, store, settings):
        self.store, self.settings = store, settings

    def acquire(self, db, run):
        existing = db.execute("SELECT * FROM resource_leases WHERE run_id=? AND status='active'", (run.run_id,)).fetchone()
        if existing:
            return json.loads(existing['devices'])
        request = run.resources or ResourceRequest(cpu_threads=run.inputs.get('cpu_threads', 1))
        leases = db.execute("SELECT * FROM resource_leases WHERE status='active'").fetchall()
        used = [json.loads(row['resources']) for row in leases]
        if (request.cpu_threads + sum(r['cpu_threads'] for r in used) > self.settings.resource_cpu_threads or
            request.ram_mb + sum(r['ram_mb'] for r in used) > self.settings.resource_ram_mb):
            return None
        devices = []
        if request.gpu_count:
            occupied = {device for row in leases for device in json.loads(row['devices'])}
            inventory = gpu_inventory()
            available = [device for device in self.settings.resource_gpu_devices if device not in occupied
                         and device in inventory and inventory[device]['total_mb']-inventory[device]['used_mb'] >= request.vram_mb]
            if len(available)<request.gpu_count:
                return None
            devices = available[:request.gpu_count]
        db.execute("INSERT INTO resource_leases VALUES(?,?,?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET status='active', heartbeat=excluded.heartbeat, devices=excluded.devices",
                   (run.run_id, request.model_dump_json(), json.dumps(devices), 'active', time.time(), None))
        return devices

    def reconcile(self):
        with self.store.connect() as db:
            db.execute("UPDATE resource_leases SET status='released',receipt=(SELECT result FROM jobs WHERE jobs.run_id=resource_leases.run_id) WHERE status='active' AND run_id IN (SELECT run_id FROM jobs WHERE status IN ('completed','failed','cancelled'))")
            db.execute("UPDATE resource_leases SET heartbeat=? WHERE status='active' AND run_id IN (SELECT run_id FROM jobs WHERE status IN ('running','cancelling'))", (time.time(),))

    def snapshot(self):
        with self.store.connect() as db:
            return [{**dict(row), 'resources':json.loads(row['resources']), 'devices':json.loads(row['devices'])} for row in db.execute('SELECT * FROM resource_leases')]
