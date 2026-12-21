#!/usr/bin/env python3
"""Exercise the local API against an isolated, disposable PostgreSQL container."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / 'apps/api/Synapsia.Api/Synapsia.Api.csproj'


def command(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True).stdout.strip()


def primary_key(table, *columns):
    return {'name': table + '_pkey', 'kind': 'primary', 'columns': list(columns)}


def request(base, method, path, body=None, headers=None):
    req = urllib.request.Request(base + path, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        content = error.read()
        return error.code, json.loads(content) if content else None


def main():
    container = None
    process = None
    password = uuid.uuid4().hex
    try:
        container = command('docker', 'run', '-d', '--rm', '-p', '127.0.0.1::5432',
                            '-e', f'POSTGRES_PASSWORD={password}', 'postgres:18.4')
        for _ in range(90):
            ready = subprocess.run(['docker', 'exec', container, 'pg_isready', '-h', '127.0.0.1', '-U', 'postgres'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if ready.returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError('PostgreSQL temporaire non disponible')
        sql = """
            CREATE TABLE public.compare_fixture (id bigint PRIMARY KEY, name text NOT NULL);
            INSERT INTO public.compare_fixture VALUES (1, 'Alice'), (2, 'Autre');
            CREATE TABLE public.rejections_fixture (id bigint PRIMARY KEY, name text NOT NULL);
            INSERT INTO public.rejections_fixture SELECT n, 'valeur_cible' FROM generate_series(1, 60) AS n;
            CREATE TABLE public.unique_index_fixture (id bigint PRIMARY KEY, name text NOT NULL);
            CREATE UNIQUE INDEX unique_index_expression ON public.unique_index_fixture (lower(name)) WHERE name <> '';
            CREATE TABLE public.unique_fixture (id bigint NOT NULL UNIQUE, name text NOT NULL);
            INSERT INTO public.unique_fixture VALUES (1, 'Alice'), (2, 'Autre');
            CREATE TABLE public.unique_with_primary (id bigint PRIMARY KEY, name text COLLATE "C" NOT NULL UNIQUE);
            CREATE TABLE public.unique_nullable (id bigint UNIQUE, name text NOT NULL);
            CREATE TABLE public.unique_multiple (id bigint NOT NULL UNIQUE, name text COLLATE "C" NOT NULL UNIQUE);
            CREATE TABLE public.unique_deferred (id bigint NOT NULL UNIQUE DEFERRABLE, name text NOT NULL);
            CREATE TABLE public.unique_index_only (id bigint NOT NULL, name text NOT NULL);
            CREATE UNIQUE INDEX unique_index_only_idx ON public.unique_index_only (id) WHERE id > 0;
            CREATE ROLE compare_reader LOGIN PASSWORD 'synthetic_reader';
            GRANT USAGE ON SCHEMA public TO compare_reader;
            GRANT SELECT ON public.compare_fixture TO compare_reader;
            GRANT SELECT, INSERT ON public.rejections_fixture TO compare_reader;
            GRANT SELECT, INSERT ON public.unique_index_fixture TO compare_reader;
            GRANT SELECT, INSERT ON public.unique_fixture, public.unique_with_primary, public.unique_nullable, public.unique_multiple, public.unique_deferred, public.unique_index_only TO compare_reader;
            CREATE TABLE public.varchar_fixture (id bigint PRIMARY KEY, label varchar(4) NOT NULL);
            INSERT INTO public.varchar_fixture VALUES (1, 'café');
            GRANT SELECT, INSERT ON public.varchar_fixture TO compare_reader;
            CREATE TABLE public.typed_fixture (id bigint PRIMARY KEY, day date NOT NULL, active boolean NOT NULL);
            INSERT INTO public.typed_fixture VALUES (1, '2024-02-29', true), (2, '2024-02-29', false), (8, 'infinity', true), (9, '-infinity', false);
            GRANT SELECT, INSERT ON public.typed_fixture TO compare_reader;
            CREATE TABLE public.numeric_fixture (id bigint PRIMARY KEY, amount numeric(5,2) NOT NULL);
            INSERT INTO public.numeric_fixture VALUES (1, 12.30), (2, 9.99), (8, 'NaN');
            GRANT SELECT, INSERT ON public.numeric_fixture TO compare_reader;
            CREATE TABLE public.text_key_fixture (code text COLLATE "C" PRIMARY KEY, label text NOT NULL);
            INSERT INTO public.text_key_fixture VALUES ('é', 'NFC'), ('é', 'NFD'), ('other', 'ancien');
            GRANT SELECT, INSERT ON public.text_key_fixture TO compare_reader;
            CREATE TABLE public.varchar_key_fixture (code varchar(4) COLLATE "C" PRIMARY KEY, label text NOT NULL);
            INSERT INTO public.varchar_key_fixture VALUES ('é', 'NFC'), ('é', 'NFD');
            GRANT SELECT, INSERT ON public.varchar_key_fixture TO compare_reader;
            CREATE TABLE public.text_key_unsupported (code text COLLATE "POSIX" PRIMARY KEY, label text NOT NULL);
            GRANT SELECT, INSERT ON public.text_key_unsupported TO compare_reader;
            CREATE TABLE public.unique_text_unsupported (code text COLLATE "POSIX" NOT NULL UNIQUE, label text NOT NULL);
            GRANT SELECT, INSERT ON public.unique_text_unsupported TO compare_reader;
            CREATE TABLE public.composite_fixture (region text COLLATE "C" NOT NULL, code integer NOT NULL, label text NOT NULL, PRIMARY KEY (code, region));
            INSERT INTO public.composite_fixture VALUES ('FR', 1, 'A'), ('FR', 2, 'ancien'), ('é', 2, 'NFC'), ('é', 2, 'NFD');
            GRANT SELECT, INSERT ON public.composite_fixture TO compare_reader;
            CREATE TABLE public.composite_unsupported (region text COLLATE "POSIX" NOT NULL, code integer NOT NULL, label text NOT NULL, PRIMARY KEY (code, region));
            GRANT SELECT, INSERT ON public.composite_unsupported TO compare_reader;
            CREATE TABLE public.unique_composite (region text COLLATE "C" NOT NULL, code integer NOT NULL, label text NOT NULL, UNIQUE (code, region));
            INSERT INTO public.unique_composite SELECT * FROM public.composite_fixture;
            GRANT SELECT, INSERT ON public.unique_composite TO compare_reader;
            CREATE TABLE public.null_fixture (id bigint PRIMARY KEY, label text);
            INSERT INTO public.null_fixture VALUES (1, NULL), (2, ''), (3, '');
            GRANT SELECT, INSERT ON public.null_fixture TO compare_reader;
            CREATE TABLE public.check_fixture (
                id bigint PRIMARY KEY, name text NOT NULL, required text NOT NULL,
                defaulted text DEFAULT 'synthetic', generated text GENERATED ALWAYS AS (name || '!') STORED,
                positive integer CHECK (positive > 0), ref_id bigint REFERENCES public.compare_fixture(id), UNIQUE(name)
            );
            CREATE FUNCTION public.fixture_trigger() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$;
            CREATE TRIGGER fixture_trigger BEFORE INSERT ON public.check_fixture FOR EACH ROW EXECUTE FUNCTION public.fixture_trigger();
            ALTER TABLE public.check_fixture ENABLE ROW LEVEL SECURITY;
            CREATE POLICY fixture_read ON public.check_fixture FOR SELECT USING (true);
            GRANT SELECT ON public.check_fixture TO compare_reader;
            GRANT INSERT (id, name) ON public.check_fixture TO compare_reader;
        """
        command('docker', 'exec', '-i', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c', sql)
        port = command('docker', 'inspect', '--format', '{{(index (index .NetworkSettings.Ports "5432/tcp") 0).HostPort}}', container)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            api_port = sock.getsockname()[1]
        base = f'http://127.0.0.1:{api_port}'
        with tempfile.TemporaryDirectory() as temp:
            environment = os.environ.copy()
            environment['CsvImport__StoragePath'] = temp
            environment['CsvImport__Python'] = sys.executable
            environment['LocalTarget__ConnectionString'] = f'Host=127.0.0.1;Port={port};Database=postgres;Username=compare_reader;Password=synthetic_reader;Pooling=false'
            process = subprocess.Popen(['dotnet', 'run', '--no-build', '--project', str(API), '--urls', base], cwd=ROOT, env=environment,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(150):
                if process.poll() is not None:
                    raise RuntimeError('L’API de test s’est arrêtée au démarrage')
                try:
                    with urllib.request.urlopen(base + '/health/live', timeout=1):
                        break
                except (OSError, urllib.error.URLError):
                    time.sleep(.1)
            else:
                raise RuntimeError('L’API de test ne répond pas')
            boundary = 'synapsia-fixture-boundary'
            csv = b'id,name\n1,Alice\n2,Bob\n3,Charlie\n4,Duplicate\n04,Again\nbad,Invalid\n'
            body = (f'--{boundary}\r\nContent-Disposition: form-data; name="delimiter"\r\n\r\n,\r\n'
                    f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="test.csv"\r\n'
                    'Content-Type: text/csv\r\n\r\n').encode() + csv + f'\r\n--{boundary}--\r\n'.encode()
            status, source = request(base, 'POST', '/api/local/sources', body, {'Content-Type': 'multipart/form-data; boundary=' + boundary})
            if status != 201:
                raise RuntimeError(f'Import refusé : HTTP {status}, {source}')
            discovery_status, discovery = request(base, 'GET', '/api/local/target/tables')
            if discovery_status != 200:
                raise RuntimeError(f'Découverte des clés refusée : HTTP {discovery_status}')
            multiple_table = next(item for item in discovery['tables'] if item['schema'] == 'public' and item['name'] == 'unique_multiple')
            multiple_keys = {item['name']: item for item in multiple_table['keys']}
            if (not multiple_keys['unique_multiple_id_key']['admissible'] or not multiple_keys['unique_multiple_name_key']['admissible']
                    or multiple_keys['unique_multiple_id_key']['columns'] != ['id'] or multiple_keys['unique_multiple_name_key']['columns'] != ['name']):
                raise RuntimeError('Clés UNIQUE multiples mal découvertes')
            nullable_table = next(item for item in discovery['tables'] if item['schema'] == 'public' and item['name'] == 'unique_nullable')
            if nullable_table['keys'][0]['admissible']:
                raise RuntimeError('Clé nullable proposée comme admissible')
            print('OK Découverte des clés explicites et exclusion des clés non admissibles')
            payload = json.dumps({'sourceId': source['id'], 'schema': 'public', 'table': 'compare_fixture',
                                  'columns': ['id', 'name'], 'compareTarget': True}).encode()
            status, response = request(base, 'POST', '/api/local/target/check-values', payload, {'Content-Type': 'application/json'})
            if status != 200:
                raise RuntimeError(f'Comparaison refusée : HTTP {status}, {response}')
            result = response['comparison']
            expected = {'examined': 3, 'excluded': 3, 'absent': 1, 'conforming': 1, 'conflicting': 1}
            if any(result.get(key) != value for key, value in expected.items()):
                raise RuntimeError(f'Compteurs inattendus : {result}')
            examples = result['examples']
            if examples != [{'logicalNumber': 1, 'status': 'conforming', 'differingColumns': []},
                            {'logicalNumber': 2, 'status': 'conflicting', 'differingColumns': ['name']},
                            {'logicalNumber': 3, 'status': 'absent', 'differingColumns': []}]:
                raise RuntimeError(f'Classements inattendus : {examples}')
            print('OK Une ligne conforme, une divergente et une absente')
            print('OK Deux lignes à clé dupliquée et une clé invalide exclues')
            if 'Alice' in json.dumps(response) or 'Bob' in json.dumps(response):
                raise RuntimeError('La réponse contient des valeurs brutes')
            print('OK Aucune valeur brute dans la réponse')
            report_request = json.dumps({'sourceId': source['id'], 'schema': 'public', 'table': 'compare_fixture',
                                         'columns': ['id', 'name'], 'createReport': True, 'rejectThreshold': 4}).encode()
            status, response = request(base, 'POST', '/api/local/target/check-values', report_request, {'Content-Type': 'application/json'})
            if status != 200:
                raise RuntimeError(f'Rapport refusé : HTTP {status}, {response}')
            report = response['report']
            if report['comparison']['examples'] != examples:
                raise RuntimeError('Colonnes divergentes absentes du rapport')
            if (report['status'] != 'partial' or report['source']['id'] != source['id'] or report['source']['sha256'] != source['sha256']
                    or report['target']['table'] != 'compare_fixture' or report['target']['primaryKey'] != 'id'
                    or report['mapping'] != [{'source': 'id', 'target': 'id', 'type': 'bigint', 'conversion': 'none', 'transform': 'none'}, {'source': 'name', 'target': 'name', 'type': 'text', 'conversion': 'none', 'transform': 'none'}]
                    or report['values']['invalidRows'] != 1 or report['key']['duplicateRows'] != 2
                    or report['rejectionThreshold'] != {'limit': 4, 'detectedDistinct': 4, 'sourceRejected': 3, 'targetConflicts': 1, 'exceeded': False}
                    or any(report['comparison'].get(key) != value for key, value in expected.items())):
                raise RuntimeError('Rapport incohérent avec la source, le mapping ou les contrôles')
            if 'Alice' in json.dumps(report) or 'Bob' in json.dumps(report):
                raise RuntimeError('Le rapport contient des valeurs brutes')
            print('OK Rapport partiel lié à la source, au mapping et aux contrôles')
            unique_request = {'sourceId': source['id'], 'schema': 'public', 'table': 'unique_fixture',
                              'columns': ['id', 'name'], 'createReport': True, 'rejectThreshold': 4}
            unique_status, unique_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(unique_request).encode(), {'Content-Type': 'application/json'})
            if unique_status != 200:
                raise RuntimeError(f'Comparaison avec clé UNIQUE refusée : HTTP {unique_status}, {unique_response}')
            unique_report = unique_response['report']
            if (unique_report['target']['keyKind'] != 'unique' or unique_report['target']['primaryKeys'] != ['id']
                    or unique_report['targetChecks']['hasAdditionalUniqueConstraints']
                    or any(unique_report['comparison'].get(key) != value for key, value in expected.items())):
                raise RuntimeError('Résultats de la clé UNIQUE incorrects')
            for table in ('unique_nullable', 'unique_multiple', 'unique_deferred', 'unique_index_only'):
                unique_request['table'] = table
                unique_status, unique_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(unique_request).encode(), {'Content-Type': 'application/json'})
                if unique_status != 422 or unique_response.get('error') != 'unsupported_primary_key':
                    raise RuntimeError(f'Clé non admissible acceptée : {table}, HTTP {unique_status}')
            print('OK Clé UNIQUE non nulle sélectionnée ; clés ambiguës, différées, nullables ou index seuls refusés')
            name_key = {'name': 'unique_multiple_name_key', 'kind': 'unique', 'columns': ['name']}
            multiple_revision_request = {'sourceId': source['id'], 'sourceSha256': source['sha256'], 'schema': 'public', 'table': 'unique_multiple',
                                         'columns': ['id', 'name'], 'rejectThreshold': 1, 'key': name_key}
            multiple_status, multiple_revision = request(base, 'POST', '/api/local/revisions', json.dumps(multiple_revision_request).encode(), {'Content-Type': 'application/json'})
            if multiple_status != 201 or multiple_revision['configuration']['key'] != name_key:
                raise RuntimeError('Clé sélectionnée non conservée dans la révision')
            multiple_check = {'sourceId': source['id'], 'schema': 'public', 'table': 'unique_multiple', 'columns': ['id', 'name'],
                              'createReport': True, 'rejectThreshold': 1, 'revisionId': multiple_revision['id'], 'key': name_key}
            multiple_status, multiple_result = request(base, 'POST', '/api/local/target/check-values', json.dumps(multiple_check).encode(), {'Content-Type': 'application/json'})
            if (multiple_status != 200 or multiple_result['report']['configuration']['key'] != name_key
                    or multiple_result['report']['target']['keyColumns'] != ['name'] or not multiple_result['report']['targetChecks']['hasAdditionalUniqueConstraints']):
                raise RuntimeError('Clé UNIQUE choisie non utilisée dans le rapport')
            multiple_check['key'] = {'name': 'unique_multiple_id_key', 'kind': 'unique', 'columns': ['id']}
            multiple_status, multiple_result = request(base, 'POST', '/api/local/target/check-values', json.dumps(multiple_check).encode(), {'Content-Type': 'application/json'})
            if multiple_status != 409 or multiple_result.get('error') != 'revision_mismatch':
                raise RuntimeError('Changement de clé accepté dans la révision')
            multiple_check['key'] = name_key
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    'ALTER TABLE public.unique_multiple DROP CONSTRAINT unique_multiple_name_key')
            multiple_status, multiple_result = request(base, 'POST', '/api/local/target/check-values', json.dumps(multiple_check).encode(), {'Content-Type': 'application/json'})
            if multiple_status != 422 or multiple_result.get('error') != 'selected_key_unavailable':
                raise RuntimeError('Clé supprimée ou remplacée non refusée')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    'ALTER TABLE public.unique_multiple ADD CONSTRAINT unique_multiple_name_key UNIQUE (id)')
            multiple_status, multiple_result = request(base, 'POST', '/api/local/target/check-values', json.dumps(multiple_check).encode(), {'Content-Type': 'application/json'})
            if multiple_status != 422 or multiple_result.get('error') != 'selected_key_unavailable':
                raise RuntimeError('Clé redéfinie sous le même nom non refusée')
            print('OK Clé choisie figée ; changement ou suppression refusés')
            alternate_key = {'name': 'unique_with_primary_name_key', 'kind': 'unique', 'columns': ['name']}
            alternate_check = {'sourceId': source['id'], 'schema': 'public', 'table': 'unique_with_primary', 'columns': ['id', 'name'],
                               'createReport': True, 'rejectThreshold': 1, 'key': alternate_key}
            alternate_status, alternate_result = request(base, 'POST', '/api/local/target/check-values', json.dumps(alternate_check).encode(), {'Content-Type': 'application/json'})
            if (alternate_status != 200 or alternate_result['report']['target']['keyColumns'] != ['name']
                    or not alternate_result['report']['targetChecks']['hasAdditionalUniqueConstraints']):
                raise RuntimeError('Clé UNIQUE alternative à la clé primaire non reconnue')
            print('OK Clé UNIQUE choisie en présence d’une clé primaire ; contrainte supplémentaire signalée')
            revision_data = {'sourceId': source['id'], 'sourceSha256': source['sha256'], 'schema': 'public', 'table': 'compare_fixture',
                             'columns': ['id', 'name'], 'rejectThreshold': 4, 'key': primary_key('compare_fixture', 'id')}
            revision_status, revision = request(base, 'POST', '/api/local/revisions', json.dumps(revision_data).encode(), {'Content-Type': 'application/json'})
            if revision_status != 201 or revision['status'] != 'draft' or revision['source']['sha256'] != source['sha256'] or not all(revision.get('runtime', {}).get(key) for key in ('implementation', 'python', 'unicode')):
                raise RuntimeError(f'Création de la révision refusée ou incorrecte : HTTP {revision_status}, {revision}')
            revision_path = '/api/local/revisions/' + revision['id']
            revision_status, fetched_revision = request(base, 'GET', revision_path)
            if revision_status != 200 or fetched_revision != revision or 'synthetic_reader' in json.dumps(revision):
                raise RuntimeError('Révision persistée incorrecte ou données de connexion exposées')
            linked = {'sourceId': source['id'], 'schema': 'public', 'table': 'compare_fixture', 'columns': ['id', 'name'],
                      'createReport': True, 'rejectThreshold': 4, 'revisionId': revision['id'], 'key': revision_data['key']}
            linked_status, linked_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(linked).encode(), {'Content-Type': 'application/json'})
            if linked_status != 200 or linked_response['report']['revisionId'] != revision['id']:
                raise RuntimeError('Rapport non associé à la révision demandée')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    "INSERT INTO public.compare_fixture (id, name) VALUES (3, 'Charlie')")
            refresh_status, refresh_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(linked).encode(), {'Content-Type': 'application/json'})
            if (refresh_status != 200 or refresh_response['report']['revisionId'] != revision['id']
                    or refresh_response['report']['comparison']['absent'] != 0 or refresh_response['report']['comparison']['conforming'] != 2
                    or linked_response['report']['comparison']['absent'] != 1 or linked_response['report']['comparison']['conforming'] != 1):
                raise RuntimeError('Nouvelle simulation ne reflétant pas la modification cible')
            old_status, old_report = request(base, 'GET', '/api/local/reports/' + linked_response['report']['id'])
            if old_status != 200 or old_report != linked_response['report']:
                raise RuntimeError('Le premier rapport a été modifié par la nouvelle simulation')
            old_obs_path = '/api/local/reports/' + linked_response['report']['id'] + '/observations'
            new_obs_path = '/api/local/reports/' + refresh_response['report']['id'] + '/observations'
            old_obs_status, old_observations = request(base, 'GET', old_obs_path)
            new_obs_status, new_observations = request(base, 'GET', new_obs_path)
            if old_obs_status != 200 or new_obs_status != 200 or old_observations != ['conforming', 'conflicting', 'absent', 'source_rejected', 'source_rejected', 'source_rejected'] or new_observations[2] != 'conforming':
                raise RuntimeError('Statuts complets par ligne incorrects')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    'DELETE FROM public.compare_fixture WHERE id = 1')
            swap_status, swap_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(linked).encode(), {'Content-Type': 'application/json'})
            if swap_status != 200 or any(swap_response['report']['comparison'][key] != linked_response['report']['comparison'][key] for key in ('absent', 'conforming', 'conflicting')):
                raise RuntimeError('Les totaux du scénario de permutation diffèrent')
            swap_obs_status, swap_observations = request(base, 'GET', '/api/local/reports/' + swap_response['report']['id'] + '/observations')
            if swap_obs_status != 200 or swap_observations[0] != 'absent' or swap_observations[2] != 'conforming':
                raise RuntimeError('Changements par ligne masqués par les totaux identiques')
            observation_file = Path(temp) / 'reports' / linked_response['report']['id'].replace('-', '') / 'observations.json'
            observation_bytes = observation_file.read_bytes(); observation_file.write_bytes(b'[]')
            altered_status, _ = request(base, 'GET', old_obs_path)
            if altered_status != 409:
                raise RuntimeError('Statuts de lignes altérés acceptés')
            observation_file.write_bytes(observation_bytes)
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    "INSERT INTO public.compare_fixture (id, name) VALUES (1, 'Alice')")
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    'DELETE FROM public.compare_fixture WHERE id = 3')
            print('OK Nouvelle simulation reflète la cible modifiée et conserve le rapport précédent')
            print('OK Statuts par ligne : permutation malgré totaux identiques et altération refusée')
            coverage = linked_response['report']['controlCoverage']
            statuses = {item['code']: item['status'] for item in coverage['controls']}
            if (coverage['version'] != 1 or coverage['approvalEligibility'] != 'not_established'
                    or statuses.get('source_integrity') != 'performed' or statuses.get('revision') != 'performed'
                    or statuses.get('engine') != 'performed' or statuses.get('runtime') != 'performed'
                    or statuses.get('values_and_keys') != 'partial' or statuses.get('target_comparison') != 'partial'
                    or statuses.get('constraints') != 'not_established' or statuses.get('execution_preconditions') != 'not_established'):
                raise RuntimeError('Périmètre des contrôles du rapport lié incorrect')
            unlinked_statuses = {item['code']: item['status'] for item in report['controlCoverage']['controls']}
            if unlinked_statuses.get('revision') != 'not_established' or unlinked_statuses.get('engine') != 'not_established':
                raise RuntimeError('Rapport sans révision présenté comme lié')
            revision_file = Path(temp) / 'revisions' / revision['id'].replace('-', '') / 'revision.json'
            revised = json.loads(revision_file.read_text(encoding='utf-8'))
            revised['runtime'] = None
            revision_file.write_text(json.dumps(revised), encoding='utf-8')
            missing_status, missing_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(linked).encode(), {'Content-Type': 'application/json'})
            if missing_status != 409 or missing_response.get('error') != 'revision_runtime_missing':
                raise RuntimeError('Ancienne révision sans version Python acceptée sans transformation')
            revision_file.write_text(json.dumps(revision), encoding='utf-8')
            print('OK Runtime enregistré même sans transformation ; ancienne révision non vérifiable refusée')
            print('OK Contrôles effectués, partiels et non établis distingués ; approbation non établie')
            linked['rejectThreshold'] = 3
            mismatch_status, mismatch = request(base, 'POST', '/api/local/target/check-values', json.dumps(linked).encode(), {'Content-Type': 'application/json'})
            if mismatch_status != 409 or mismatch.get('error') != 'revision_mismatch':
                raise RuntimeError('Modification de la révision non refusée')
            print('OK Révision figée enregistrée et rapport lié à sa référence')
            print('OK Configuration différente refusée pour la même révision')
            signature = report.get('targetSignature') or {}
            if signature.get('version') != 1 or signature.get('algorithm') != 'sha256' or len(signature.get('sha256', '')) != 64:
                raise RuntimeError('Empreinte de cible manquante ou incorrecte')
            signature_path = '/api/local/reports/' + report['id'] + '/check-target'
            def expect_signature(expected):
                signature_status, signature_response = request(base, 'POST', signature_path)
                if signature_status != 200 or signature_response.get('status') != expected:
                    raise RuntimeError(f'Contrôle d’empreinte inattendu : HTTP {signature_status}, {signature_response}')
            preconditions_path = '/api/local/reports/' + linked_response['report']['id'] + '/check-preconditions'
            def expect_preconditions(expected_source, expected_target, expected_overall):
                check_status, check_response = request(base, 'POST', preconditions_path)
                expected_check = {'source': expected_source, 'target': expected_target, 'overall': expected_overall}
                if check_status != 200 or any(check_response.get(key) != value for key, value in expected_check.items()):
                    raise RuntimeError(f'Contrôle conjoint inattendu : HTTP {check_status}, {check_response}')
            expect_signature('unchanged')
            expect_signature('unchanged')
            expect_preconditions('intact', 'unchanged', 'no_change_detected')
            check_status, check_response = request(base, 'POST', preconditions_path)
            if check_status != 200 or check_response['engine'] != 'unchanged' or check_response['runtime'] != 'unchanged' or check_response['rejections'] != 'intact' or check_response['privileges'] != 'unchanged':
                raise RuntimeError('Moteur non reconnu sur le rapport lié')
            linked_report_file = Path(temp) / 'reports' / linked_response['report']['id'].replace('-', '') / 'report.json'
            original_report_bytes = linked_report_file.read_bytes()
            legacy_runtime_report = json.loads(original_report_bytes)
            legacy_runtime_report['runtime'] = None
            linked_report_file.write_text(json.dumps(legacy_runtime_report), encoding='utf-8')
            check_status, check_response = request(base, 'POST', preconditions_path)
            if check_status != 200 or check_response['runtime'] != 'not_available' or check_response['overall'] != 'new_report_required':
                raise RuntimeError('Ancien rapport sans runtime considéré vérifiable')
            linked_report_file.write_bytes(original_report_bytes)
            for grant_sql, revoke_sql in [
                ('GRANT INSERT (name) ON public.compare_fixture TO compare_reader', 'REVOKE INSERT (name) ON public.compare_fixture FROM compare_reader'),
                ('GRANT INSERT ON public.compare_fixture TO compare_reader', 'REVOKE INSERT ON public.compare_fixture FROM compare_reader'),
            ]:
                command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c', grant_sql)
                expect_signature('unchanged')
                check_status, check_response = request(base, 'POST', preconditions_path)
                if check_status != 200 or check_response['privileges'] != 'changed' or check_response['overall'] != 'new_report_required':
                    raise RuntimeError('Changement de droits INSERT non détecté')
                command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c', revoke_sql)
                expect_preconditions('intact', 'unchanged', 'no_change_detected')
            print('OK Changements de droits INSERT par colonne et sur la table détectés')
            linked_details = Path(temp) / 'reports' / linked_response['report']['id'].replace('-', '') / 'rejections.json'
            linked_bytes = linked_details.read_bytes()
            linked_details.write_bytes(b'[]')
            check_status, check_response = request(base, 'POST', preconditions_path)
            if check_status != 200 or check_response['rejections'] != 'changed' or check_response['overall'] != 'new_report_required':
                raise RuntimeError('Détails de rejets altérés non détectés')
            linked_details.unlink()
            check_status, check_response = request(base, 'POST', preconditions_path)
            if check_status != 200 or check_response['rejections'] != 'missing' or check_response['overall'] != 'new_report_required':
                raise RuntimeError('Détails de rejets absents non détectés')
            linked_details.write_bytes(linked_bytes)
            expect_preconditions('intact', 'unchanged', 'no_change_detected')
            print('OK Préconditions : détails des rejets intacts, modifiés et absents distingués')
            old_status, old_check = request(base, 'POST', '/api/local/reports/' + report['id'] + '/check-preconditions')
            if old_status != 200 or old_check['engine'] != 'not_available' or old_check['overall'] != 'new_report_required':
                raise RuntimeError('Rapport sans empreinte moteur considéré vérifiable')
            print('OK Empreinte de cible stable sans changement')
            print('OK Source et cible vérifiées ensemble sans changement détecté')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    'ALTER TABLE public.compare_fixture ADD COLUMN added text')
            expect_signature('changed')
            expect_preconditions('intact', 'changed', 'new_report_required')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    'ALTER TABLE public.compare_fixture DROP COLUMN added')
            expect_signature('unchanged')
            print('OK Changement de colonne détecté ; état initial retrouvé')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    "ALTER TABLE public.compare_fixture ALTER COLUMN name SET DEFAULT 'New'")
            expect_signature('changed')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    'ALTER TABLE public.compare_fixture ALTER COLUMN name DROP DEFAULT')
            expect_signature('unchanged')
            print('OK Changement de défaut détecté')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    'CREATE INDEX compare_name_idx ON public.compare_fixture(name)')
            expect_signature('changed')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    'DROP INDEX public.compare_name_idx')
            expect_signature('unchanged')
            print('OK Changement d’index détecté')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    'ALTER TABLE public.compare_fixture RENAME TO compare_fixture_renamed')
            expect_signature('target_unavailable')
            expect_preconditions('intact', 'target_unavailable', 'inconclusive')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    'ALTER TABLE public.compare_fixture_renamed RENAME TO compare_fixture')
            expect_signature('unchanged')
            print('OK Table introuvable signalée sans conclure à une cible inchangée')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    'REVOKE SELECT ON public.compare_fixture FROM compare_reader')
            expect_signature('target_unavailable')
            check_status, check_response = request(base, 'POST', preconditions_path)
            if check_status != 200 or check_response['privileges'] != 'changed' or check_response['overall'] != 'new_report_required':
                raise RuntimeError('Perte du droit SELECT non détectée dans les préconditions')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    'GRANT SELECT ON public.compare_fixture TO compare_reader')
            expect_signature('unchanged')
            print('OK Perte du droit de lecture signalée comme cible inaccessible')
            if report['configuration'] != {'columns': ['id', 'name'], 'rejectThreshold': 4, 'conversions': ['none', 'none'], 'transforms': ['none', 'none'], 'key': None}:
                raise RuntimeError('Configuration du rapport incorrecte')
            status, restored = request(base, 'GET', '/api/local/reports/' + report['id'])
            if status != 200 or restored != report:
                raise RuntimeError('Rapport enregistré différent du rapport généré')
            print('OK Configuration et rapport sauvegardés avec une référence')
            legacy_id = str(uuid.uuid4())
            legacy = dict(report)
            legacy['id'] = legacy_id
            legacy.pop('targetSignature')
            legacy_dir = Path(temp) / 'reports' / legacy_id.replace('-', '')
            legacy_dir.mkdir(parents=True)
            (legacy_dir / 'report.json').write_text(json.dumps(legacy), encoding='utf-8')
            legacy_status, legacy_response = request(base, 'POST', '/api/local/reports/' + legacy_id + '/check-target')
            if legacy_status != 200 or legacy_response.get('status') != 'not_available':
                raise RuntimeError('Rapport ancien sans empreinte mal traité')
            legacy_status, legacy_response = request(base, 'POST', '/api/local/reports/' + legacy_id + '/check-preconditions')
            if legacy_status != 200 or legacy_response.get('source') != 'intact' or legacy_response.get('target') != 'not_available' or legacy_response.get('overall') != 'new_report_required':
                raise RuntimeError('Contrôle conjoint d’un ancien rapport incorrect')
            print('OK Rapport ancien sans empreinte indiqué comme non vérifiable')
            print('OK Quatre rejets distincts atteignent le seuil sans le dépasser')
            for threshold, error_code in [(3, None), (7, 'invalid_reject_threshold'), (-1, 'invalid_reject_threshold'), (None, 'invalid_reject_threshold')]:
                threshold_request = json.dumps({'sourceId': source['id'], 'schema': 'public', 'table': 'compare_fixture',
                                                'columns': ['id', 'name'], 'createReport': True, 'rejectThreshold': threshold}).encode()
                threshold_status, threshold_response = request(base, 'POST', '/api/local/target/check-values', threshold_request, {'Content-Type': 'application/json'})
                if error_code:
                    if threshold_status != 422 or threshold_response.get('error') != error_code:
                        raise RuntimeError('Un seuil invalide a été accepté')
                else:
                    threshold_report = threshold_response.get('report', {})
                    if threshold_status != 200 or not threshold_report['rejectionThreshold']['exceeded'] or 'reject_threshold_exceeded' not in [item['code'] for item in threshold_report['findings']['blocking']]:
                        raise RuntimeError('Le dépassement du seuil n’a pas été signalé')
            print('OK Seuil dépassé bloquant et seuils invalides refusés')
            checks = report['targetChecks']
            if not checks['canSelect'] or checks['canInsert'] or checks['missingRequiredColumns'] or checks['mappedColumnsWithoutInsert'] != ['id', 'name'] or checks['hasStandaloneUniqueIndexes']:
                raise RuntimeError('Droits ou colonnes obligatoires mal identifiés')
            print('OK Droits de lecture et absence de droit INSERT constatés')
            blocking = [item['code'] for item in report['findings']['blocking']]
            review = [item['code'] for item in report['findings']['review']]
            if blocking.count('mapped_column_insert_denied') != 2 or not {'invalid_values', 'duplicate_keys', 'target_conflicts', 'simulation_incomplete'} <= set(review):
                raise RuntimeError('Classement des constats incorrect')
            print('OK Droits manquants bloquants ; rejets et conflits à examiner')
            check_request = json.dumps({'sourceId': source['id'], 'schema': 'public', 'table': 'check_fixture',
                                        'columns': ['id', 'name'], 'createReport': True, 'rejectThreshold': 3}).encode()
            status, response = request(base, 'POST', '/api/local/target/check-values', check_request, {'Content-Type': 'application/json'})
            if status != 200:
                raise RuntimeError(f'Contrôle de la cible refusé : HTTP {status}, {response}')
            check_report = response['report']
            checks = check_report['targetChecks']
            flags = ['hasCheckConstraints', 'hasForeignKeys', 'hasAdditionalUniqueConstraints', 'hasUserTriggers', 'rowSecurityEnabled', 'rowSecurityActive']
            if (not all(checks[flag] for flag in flags) or checks['canInsert']
                    or checks['missingRequiredColumns'] != ['required'] or checks['defaultsToReview'] != ['defaulted']
                    or checks['generatedToReview'] != ['generated'] or checks['mappedColumnsWithoutInsert']):
                raise RuntimeError(f'Constats de la cible incorrects : {checks}')
            print('OK Colonne obligatoire, défaut et génération à examiner')
            print('OK Contraintes, déclencheur et sécurité des lignes signalés')
            blocking = [item['code'] for item in check_report['findings']['blocking']]
            review = [item['code'] for item in check_report['findings']['review']]
            if not {'required_column_unmapped', 'foreign_keys_out_of_scope', 'user_triggers_out_of_scope'} <= set(blocking):
                raise RuntimeError('Points bloquants de la cible manquants')
            if 'mapped_column_insert_denied' in blocking or not {'default_unverified', 'generation_unverified', 'check_constraints_unverified', 'unique_constraints_unverified', 'row_security_unverified'} <= set(review):
                raise RuntimeError('Droits par colonne ou éléments à vérifier mal classés')
            print('OK Droits INSERT par colonne reconnus malgré l’absence de droit sur toute la table')
            print('OK Points bloquants et éléments à vérifier distingués')
            if checks['hasStandaloneUniqueIndexes']:
                raise RuntimeError('Une contrainte UNIQUE a été signalée comme index indépendant')
            index_request = {'sourceId': source['id'], 'schema': 'public', 'table': 'unique_index_fixture',
                             'columns': ['id', 'name'], 'createReport': True, 'rejectThreshold': 3}
            index_status, index_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(index_request).encode(), {'Content-Type': 'application/json'})
            if index_status != 200:
                raise RuntimeError(f'Rapport avec index unique refusé : HTTP {index_status}')
            index_report = index_response['report']
            if (not index_report['targetChecks']['hasStandaloneUniqueIndexes'] or index_report['targetChecks']['hasAdditionalUniqueConstraints']
                    or 'unique_indexes_unverified' not in [item['code'] for item in index_report['findings']['review']]):
                raise RuntimeError('Index unique partiel et expression non signalé à examiner')
            saved_status, saved_index_report = request(base, 'GET', '/api/local/reports/' + index_report['id'])
            if saved_status != 200 or saved_index_report != index_report:
                raise RuntimeError('Constat de l’index unique non conservé dans le rapport')
            print('OK Index unique indépendant partiel et expression signalé sans doublon avec une contrainte')
            varchar_csv = 'id,label\n1,café\n2,🙂🙂🙂🙂\n3,🙂🙂🙂🙂🙂\n4,abc  \n5,a\x00b\n'.encode('utf-8')
            varchar_body = (f'--{boundary}\r\nContent-Disposition: form-data; name="delimiter"\r\n\r\n,\r\n'
                            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="varchar.csv"\r\n'
                            'Content-Type: text/csv\r\n\r\n').encode() + varchar_csv + f'\r\n--{boundary}--\r\n'.encode()
            varchar_status, varchar_source = request(base, 'POST', '/api/local/sources', varchar_body, {'Content-Type': 'multipart/form-data; boundary=' + boundary})
            if varchar_status != 201:
                raise RuntimeError(f'Import varchar refusé : HTTP {varchar_status}, {varchar_source}')
            varchar_request = {'sourceId': varchar_source['id'], 'schema': 'public', 'table': 'varchar_fixture',
                               'columns': ['id', 'label'], 'createReport': True, 'rejectThreshold': 3}
            varchar_status, varchar_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(varchar_request).encode(), {'Content-Type': 'application/json'})
            if varchar_status != 200:
                raise RuntimeError(f'Contrôle varchar refusé : HTTP {varchar_status}, {varchar_response}')
            varchar_report = varchar_response['report']
            varchar_comparison = varchar_report['comparison']
            if (varchar_report['values']['invalidRows'] != 3 or varchar_comparison['examined'] != 2 or varchar_comparison['excluded'] != 3
                    or varchar_comparison['conforming'] != 1 or varchar_comparison['absent'] != 1
                    or [row['reasons'][0]['reason'] for row in varchar_report['values']['errors']] != ['text_too_long', 'text_too_long', 'text_nul']
                    or varchar_report['rejectionThreshold']['detectedDistinct'] != 3 or varchar_report['rejectionThreshold']['exceeded']):
                raise RuntimeError('Résultats varchar incorrects')
            if 'café' in json.dumps(varchar_report, ensure_ascii=False) or '🙂' in json.dumps(varchar_report, ensure_ascii=False):
                raise RuntimeError('Valeurs texte présentes dans le rapport')
            print('OK varchar : bornes Unicode, espaces excédentaires et caractère nul contrôlés')
            print('OK Comparaison varchar et bilan de rejets sans valeur brute')
            typed_csv = b'id,day,active\n1,2024-02-29,true\n2,2024-03-01,true\n3,2023-02-29,false\n4,20240229,true\n5,2024-01-01,TRUE\n6,0000-01-01,false\n7,2025-01-01,false\n8,9999-12-31,true\n9,0001-01-01,false\n'
            typed_body = (f'--{boundary}\r\nContent-Disposition: form-data; name="delimiter"\r\n\r\n,\r\n'
                          f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="typed.csv"\r\n'
                          'Content-Type: text/csv\r\n\r\n').encode() + typed_csv + f'\r\n--{boundary}--\r\n'.encode()
            typed_status, typed_source = request(base, 'POST', '/api/local/sources', typed_body, {'Content-Type': 'multipart/form-data; boundary=' + boundary})
            if typed_status != 201:
                raise RuntimeError(f'Import typé refusé : HTTP {typed_status}, {typed_source}')
            typed_revision_request = {'sourceId': typed_source['id'], 'sourceSha256': typed_source['sha256'], 'schema': 'public', 'table': 'typed_fixture',
                                      'columns': ['id', 'day', 'active'], 'conversions': ['none', 'date_yyyy_mm_dd', 'bool_true_false'], 'rejectThreshold': 7, 'key': primary_key('typed_fixture', 'id')}
            typed_status, typed_revision = request(base, 'POST', '/api/local/revisions', json.dumps(typed_revision_request).encode(), {'Content-Type': 'application/json'})
            if typed_status != 201 or typed_revision['configuration']['conversions'] != typed_revision_request['conversions']:
                raise RuntimeError(f'Révision typée refusée : HTTP {typed_status}, {typed_revision}')
            typed_check = {'sourceId': typed_source['id'], 'schema': 'public', 'table': 'typed_fixture', 'columns': ['id', 'day', 'active'],
                           'conversions': ['none', 'date_yyyy_mm_dd', 'bool_true_false'], 'revisionId': typed_revision['id'], 'createReport': True, 'rejectThreshold': 7, 'key': typed_revision_request['key']}
            typed_status, typed_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(typed_check).encode(), {'Content-Type': 'application/json'})
            if typed_status != 200:
                raise RuntimeError(f'Rapport typé refusé : HTTP {typed_status}, {typed_response}')
            typed_report = typed_response['report']
            typed_comparison = typed_report['comparison']
            if (typed_report['values']['invalidRows'] != 4 or typed_comparison['examined'] != 5 or typed_comparison['excluded'] != 4
                    or typed_comparison['conforming'] != 1 or typed_comparison['conflicting'] != 3 or typed_comparison['absent'] != 1
                    or typed_report['rejectionThreshold']['detectedDistinct'] != 7 or typed_report['rejectionThreshold']['exceeded']
                    or typed_report['configuration']['conversions'] != typed_revision_request['conversions']):
                raise RuntimeError('Résultats date et booléen incorrects')
            typed_examples = {item['logicalNumber']: item for item in typed_comparison['examples']}
            if typed_examples[2]['differingColumns'] != ['day', 'active']:
                raise RuntimeError('Les deux colonnes divergentes ne sont pas identifiées')
            print('OK Colonnes divergentes identifiées sans afficher les valeurs')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    "UPDATE public.typed_fixture SET day = '2024-03-01' WHERE id = 2")
            refreshed_status, refreshed_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(typed_check).encode(), {'Content-Type': 'application/json'})
            if refreshed_status != 200:
                raise RuntimeError('Nouvelle simulation typée refusée')
            refreshed_report = refreshed_response['report']
            status_a, rows_a = request(base, 'GET', '/api/local/reports/' + typed_report['id'] + '/observations')
            status_b, rows_b = request(base, 'GET', '/api/local/reports/' + refreshed_report['id'] + '/observations')
            details_a_status, details_a = request(base, 'GET', '/api/local/reports/' + typed_report['id'] + '/rejections')
            details_b_status, details_b = request(base, 'GET', '/api/local/reports/' + refreshed_report['id'] + '/rejections')
            if any(status != 200 for status in (status_a, status_b, details_a_status, details_b_status)):
                raise RuntimeError('Observations ou motifs de la simulation indisponibles')
            old_columns = {item['target'] for item in details_a if item['logicalNumber'] == 2 and item['code'] == 'target_conflict'}
            new_columns = {item['target'] for item in details_b if item['logicalNumber'] == 2 and item['code'] == 'target_conflict'}
            if rows_a != rows_b or rows_a[1] != 'conflicting' or old_columns != {'day', 'active'} or new_columns != {'active'}:
                raise RuntimeError('Modification de motifs sous statut inchangé non retrouvée')
            command('docker', 'exec', container, 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-c',
                    "UPDATE public.typed_fixture SET day = '2024-02-29' WHERE id = 2")
            print('OK Motifs de divergence modifiés malgré un statut inchangé')
            typed_check['conversions'] = ['none', 'none', 'bool_true_false']
            typed_status, typed_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(typed_check).encode(), {'Content-Type': 'application/json'})
            if typed_status != 409 or typed_response.get('error') != 'revision_mismatch':
                raise RuntimeError('Modification de conversion de la révision non refusée')
            typed_check.pop('revisionId')
            typed_status, typed_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(typed_check).encode(), {'Content-Type': 'application/json'})
            if typed_status != 422 or typed_response.get('error') != 'mapping_conversion_mismatch':
                raise RuntimeError('Conversion de date absente non refusée')
            print('OK Dates et booléens contrôlés et comparés selon les conversions explicites')
            print('OK Dates infinies distinctes des bornes civiles')
            print('OK Conversions figées dans la révision ; formats invalides refusés')
            numeric_csv = b'id;amount\n1;12,300\n2;12,30\n3;999,99\n4;1000,00\n5;12,301\n6;1e2\n7;1.25\n8;0,00\n9;-999,99\n10;+0000,00\n11; 1,00\n'
            numeric_body = (f'--{boundary}\r\nContent-Disposition: form-data; name="delimiter"\r\n\r\n;\r\n'
                            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="numeric.csv"\r\n'
                            'Content-Type: text/csv\r\n\r\n').encode() + numeric_csv + f'\r\n--{boundary}--\r\n'.encode()
            numeric_status, numeric_source = request(base, 'POST', '/api/local/sources', numeric_body, {'Content-Type': 'multipart/form-data; boundary=' + boundary})
            if numeric_status != 201:
                raise RuntimeError(f'Import décimal refusé : HTTP {numeric_status}, {numeric_source}')
            numeric_revision_request = {'sourceId': numeric_source['id'], 'sourceSha256': numeric_source['sha256'], 'schema': 'public', 'table': 'numeric_fixture',
                                        'columns': ['id', 'amount'], 'conversions': ['none', 'decimal_comma'], 'rejectThreshold': 7, 'key': primary_key('numeric_fixture', 'id')}
            numeric_status, numeric_revision = request(base, 'POST', '/api/local/revisions', json.dumps(numeric_revision_request).encode(), {'Content-Type': 'application/json'})
            if numeric_status != 201 or numeric_revision['configuration']['conversions'] != numeric_revision_request['conversions']:
                raise RuntimeError(f'Révision décimale refusée : HTTP {numeric_status}, {numeric_revision}')
            numeric_check = {'sourceId': numeric_source['id'], 'schema': 'public', 'table': 'numeric_fixture', 'columns': ['id', 'amount'],
                             'conversions': ['none', 'decimal_comma'], 'revisionId': numeric_revision['id'], 'createReport': True, 'rejectThreshold': 7, 'key': numeric_revision_request['key']}
            numeric_status, numeric_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(numeric_check).encode(), {'Content-Type': 'application/json'})
            if numeric_status != 200:
                raise RuntimeError(f'Rapport décimal refusé : HTTP {numeric_status}, {numeric_response}')
            numeric_report = numeric_response['report']
            numeric_comparison = numeric_report['comparison']
            if (numeric_report['values']['invalidRows'] != 5 or numeric_comparison['examined'] != 6 or numeric_comparison['excluded'] != 5
                    or numeric_comparison['conforming'] != 1 or numeric_comparison['conflicting'] != 2 or numeric_comparison['absent'] != 3
                    or numeric_report['rejectionThreshold']['detectedDistinct'] != 7 or numeric_report['rejectionThreshold']['exceeded']
                    or [row['reasons'][0]['reason'] for row in numeric_report['values']['errors']] != ['decimal_range', 'decimal_scale', 'decimal_format', 'decimal_format', 'decimal_format']):
                raise RuntimeError('Résultats décimaux incorrects')
            numeric_check['conversions'] = ['none', 'decimal_dot']
            numeric_status, numeric_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(numeric_check).encode(), {'Content-Type': 'application/json'})
            if numeric_status != 409 or numeric_response.get('error') != 'revision_mismatch':
                raise RuntimeError('Changement de séparateur de la révision non refusé')
            numeric_check.pop('revisionId')
            numeric_check['conversions'] = ['none', 'none']
            numeric_status, numeric_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(numeric_check).encode(), {'Content-Type': 'application/json'})
            if numeric_status != 422 or numeric_response.get('error') != 'mapping_conversion_mismatch':
                raise RuntimeError('Séparateur décimal absent non refusé')
            print('OK Décimaux exacts : précision, échelle, formats et séparateur contrôlés')
            print('OK Comparaison décimale, NaN cible et révision du séparateur contrôlés')
            key_csv = 'code;label\né;NFC\ne\u0301;NFD\nnew;Nouveau\nother;modifié\ndup;A\ndup;B\n;Vide\n'.encode('utf-8')
            key_body = (f'--{boundary}\r\nContent-Disposition: form-data; name="delimiter"\r\n\r\n;\r\n'
                        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="key.csv"\r\n'
                        'Content-Type: text/csv\r\n\r\n').encode() + key_csv + f'\r\n--{boundary}--\r\n'.encode()
            key_status, key_source = request(base, 'POST', '/api/local/sources', key_body, {'Content-Type': 'multipart/form-data; boundary=' + boundary})
            if key_status != 201:
                raise RuntimeError(f'Import clé textuelle refusé : HTTP {key_status}, {key_source}')
            key_request = {'sourceId': key_source['id'], 'schema': 'public', 'table': 'text_key_fixture', 'columns': ['code', 'label'], 'createReport': True, 'rejectThreshold': 4}
            key_status, key_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(key_request).encode(), {'Content-Type': 'application/json'})
            if key_status != 200:
                raise RuntimeError(f'Contrôle clé textuelle refusé : HTTP {key_status}, {key_response}')
            key_report = key_response['report']; key_comparison = key_report['comparison']
            if (key_report['key']['type'] != 'text' or key_report['key']['duplicateGroups'] != 1 or key_report['key']['duplicateRows'] != 2
                    or key_report['key']['invalidKeyRows'] != 1 or key_report['key']['sourceRejectedRows'] != 3
                    or key_comparison['examined'] != 4 or key_comparison['conforming'] != 2 or key_comparison['absent'] != 1 or key_comparison['conflicting'] != 1
                    or key_report['rejectionThreshold']['detectedDistinct'] != 4 or key_report['rejectionThreshold']['exceeded']):
                raise RuntimeError('Résultats de clé textuelle incorrects')
            print('OK Clés texte : Unicode exact, doublons et clé vide contrôlés')
            key_request['table'] = 'varchar_key_fixture'
            key_status, key_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(key_request).encode(), {'Content-Type': 'application/json'})
            if key_status != 200:
                raise RuntimeError(f'Contrôle clé varchar refusé : HTTP {key_status}, {key_response}')
            varchar_key = key_response['report']
            if (varchar_key['key']['type'] != 'character varying(4)' or varchar_key['key']['invalidKeyRows'] != 2
                    or varchar_key['comparison']['examined'] != 3 or varchar_key['comparison']['conforming'] != 2 or varchar_key['comparison']['absent'] != 1
                    or varchar_key['rejectionThreshold']['detectedDistinct'] != 4):
                raise RuntimeError('Résultats de clé varchar incorrects')
            print('OK Clé varchar : longueur et comparaison sous collation C contrôlées')
            key_request['table'] = 'text_key_unsupported'
            key_status, key_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(key_request).encode(), {'Content-Type': 'application/json'})
            if key_status != 422 or key_response.get('error') != 'unsupported_text_collation':
                raise RuntimeError('Collation textuelle non compatible acceptée')
            key_request['table'] = 'unique_text_unsupported'
            key_status, key_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(key_request).encode(), {'Content-Type': 'application/json'})
            if key_status != 422 or key_response.get('error') != 'unsupported_text_collation':
                raise RuntimeError('Collation textuelle UNIQUE non compatible acceptée')
            print('OK Collation de clé non prise en charge refusée')
            composite_csv = 'region;code;label\nFR;001;A\nFR;2;B\nUS;1;C\ndup;3;D\ndup;03;\x00\n;4;Vide\nFR;x;Invalide\né;2;NFC\ne\u0301;2;NFD\n'.encode('utf-8')
            composite_body = (f'--{boundary}\r\nContent-Disposition: form-data; name="delimiter"\r\n\r\n;\r\n'
                              f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="composite.csv"\r\n'
                              'Content-Type: text/csv\r\n\r\n').encode() + composite_csv + f'\r\n--{boundary}--\r\n'.encode()
            composite_status, composite_source = request(base, 'POST', '/api/local/sources', composite_body, {'Content-Type': 'multipart/form-data; boundary=' + boundary})
            if composite_status != 201:
                raise RuntimeError(f'Import clé composite refusé : HTTP {composite_status}, {composite_source}')
            composite_request = {'sourceId': composite_source['id'], 'schema': 'public', 'table': 'composite_fixture',
                                 'columns': ['region', 'code', 'label'], 'createReport': True, 'rejectThreshold': 5}
            composite_status, composite_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(composite_request).encode(), {'Content-Type': 'application/json'})
            if composite_status != 200:
                raise RuntimeError(f'Contrôle clé composite refusé : HTTP {composite_status}, {composite_response}')
            composite_report = composite_response['report']; composite_comparison = composite_report['comparison']
            if (composite_report['target']['primaryKeys'] != ['code', 'region'] or composite_report['key']['type'] != 'composite'
                    or composite_report['key']['types'] != ['integer', 'text'] or composite_report['key']['duplicateGroups'] != 1
                    or composite_report['key']['duplicateRows'] != 2 or composite_report['key']['invalidKeyRows'] != 2
                    or composite_report['key']['sourceRejectedRows'] != 4 or composite_report['values']['invalidRows'] != 3
                    or composite_comparison['examined'] != 5 or composite_comparison['conforming'] != 3
                    or composite_comparison['conflicting'] != 1 or composite_comparison['absent'] != 1
                    or composite_report['rejectionThreshold']['detectedDistinct'] != 5 or composite_report['rejectionThreshold']['exceeded']):
                raise RuntimeError('Résultats de clé composite incorrects')
            print('OK Clé composite : ordre, doublons et rejets distincts contrôlés')
            print('OK Clé composite : Unicode exact et comparaison typée contrôlés')
            unique_composite_request = dict(composite_request, table='unique_composite')
            unique_status, unique_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(unique_composite_request).encode(), {'Content-Type': 'application/json'})
            if unique_status != 200 or unique_response['report']['target']['keyKind'] != 'unique' or unique_response['report']['target']['primaryKeys'] != ['code', 'region'] or unique_response['report']['key']['duplicateRows'] != 2 or unique_response['report']['comparison']['conforming'] != 3:
                raise RuntimeError('Clé UNIQUE composite non correctement comparée')
            print('OK Clé UNIQUE composite : ordre, Unicode et doublons contrôlés')
            missing_component = dict(composite_request, columns=['region', '', 'label'])
            composite_status, composite_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(missing_component).encode(), {'Content-Type': 'application/json'})
            if composite_status != 422 or composite_response.get('error') != 'primary_key_unmapped':
                raise RuntimeError('Clé composite incomplète acceptée')
            composite_request['table'] = 'composite_unsupported'
            composite_status, composite_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(composite_request).encode(), {'Content-Type': 'application/json'})
            if composite_status != 422 or composite_response.get('error') != 'unsupported_text_collation':
                raise RuntimeError('Collation composite non compatible acceptée')
            print('OK Composante manquante et collation composite incompatible refusées')
            trim_csv = b'id,name\n 1 , Alice \n 2 , Bob \n 3 , Charlie \n 4 , D \n04,E\n x , Invalid \n'
            trim_body = (f'--{boundary}\r\nContent-Disposition: form-data; name="delimiter"\r\n\r\n,\r\n'
                         f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="trim.csv"\r\n'
                         'Content-Type: text/csv\r\n\r\n').encode() + trim_csv + f'\r\n--{boundary}--\r\n'.encode()
            trim_status, trim_source = request(base, 'POST', '/api/local/sources', trim_body, {'Content-Type': 'multipart/form-data; boundary=' + boundary})
            if trim_status != 201:
                raise RuntimeError(f'Import pour trim refusé : HTTP {trim_status}, {trim_source}')
            trim_check = {'sourceId': trim_source['id'], 'schema': 'public', 'table': 'compare_fixture', 'columns': ['id', 'name']}
            trim_status, trim_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(trim_check).encode(), {'Content-Type': 'application/json'})
            if trim_status != 200 or trim_response['invalidRows'] != 5:
                raise RuntimeError('Des espaces ont été retirés implicitement')
            if 'preview' in trim_response:
                raise RuntimeError('Aperçu de valeurs divulgué sans demande')
            preview_request = {**trim_check, 'transforms': ['trim', 'trim'], 'preview': True}
            preview_status, preview_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(preview_request).encode(), {'Content-Type': 'application/json'})
            if (preview_status != 200 or preview_response['preview'][0]['fields'][0]['before'] != ' 1 '
                    or preview_response['preview'][0]['fields'][0]['after'] != '1'
                    or preview_response['preview'][0]['fields'][1]['after'] != 'Alice'
                    or preview_response['preview'][5]['fields'][0]['errors'] != ['integer_format']
                    or preview_response['preview'][5]['fields'][0]['after'] is not None):
                raise RuntimeError('Aperçu des transformations incorrect')
            preview_request['createReport'] = True
            preview_status, _ = request(base, 'POST', '/api/local/target/check-values', json.dumps(preview_request).encode(), {'Content-Type': 'application/json'})
            if preview_status != 400:
                raise RuntimeError('Aperçu de valeurs accepté dans un rapport')
            print('OK Aperçu explicite avant et après transformation, avec erreurs et sans rapport')
            trim_revision_data = {'sourceId': trim_source['id'], 'sourceSha256': trim_source['sha256'], 'schema': 'public', 'table': 'compare_fixture',
                                  'columns': ['id', 'name'], 'rejectThreshold': 4, 'transforms': ['trim', 'trim'], 'key': primary_key('compare_fixture', 'id')}
            trim_status, trim_revision = request(base, 'POST', '/api/local/revisions', json.dumps(trim_revision_data).encode(), {'Content-Type': 'application/json'})
            if trim_status != 201 or trim_revision['configuration']['transforms'] != ['trim', 'trim']:
                raise RuntimeError('Révision avec trim non enregistrée')
            trim_check.update({'transforms': ['trim', 'trim'], 'revisionId': trim_revision['id'], 'createReport': True, 'rejectThreshold': 4, 'key': trim_revision_data['key']})
            trim_status, trim_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(trim_check).encode(), {'Content-Type': 'application/json'})
            if trim_status != 200:
                raise RuntimeError(f'Contrôle avec trim refusé : HTTP {trim_status}, {trim_response}')
            trim_report = trim_response['report']; trim_comparison = trim_report['comparison']
            if (trim_report['revisionId'] != trim_revision['id'] or trim_report['configuration']['transforms'] != ['trim', 'trim']
                    or trim_report['values']['invalidRows'] != 1 or trim_report['key']['duplicateRows'] != 2
                    or trim_report['key']['sourceRejectedRows'] != 3 or trim_report['rejectionThreshold']['detectedDistinct'] != 4
                    or trim_comparison['examined'] != 3 or trim_comparison['conforming'] != 1 or trim_comparison['conflicting'] != 1 or trim_comparison['absent'] != 1):
                raise RuntimeError('Résultats de trim incorrects')
            trim_check['transforms'] = ['none', 'trim']
            trim_status, trim_response = request(base, 'POST', '/api/local/target/check-values', json.dumps(trim_check).encode(), {'Content-Type': 'application/json'})
            if trim_status != 409 or trim_response.get('error') != 'revision_mismatch':
                raise RuntimeError('Modification de trim dans la révision acceptée')
            print('OK Espaces conservés par défaut et trim explicite avant conversion')
            print('OK Clés transformées, bilan et comparaison cohérents ; révision figée')
            null_csv = b'id,label\n1,\n2,\n3,   \n4,\n'
            null_body = (f'--{boundary}\r\nContent-Disposition: form-data; name="delimiter"\r\n\r\n,\r\n'
                         f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="null.csv"\r\n'
                         'Content-Type: text/csv\r\n\r\n').encode() + null_csv + f'\r\n--{boundary}--\r\n'.encode()
            null_status, null_source = request(base, 'POST', '/api/local/sources', null_body, {'Content-Type': 'multipart/form-data; boundary=' + boundary})
            if null_status != 201:
                raise RuntimeError('Import du scénario NULL refusé')
            null_check = {'sourceId': null_source['id'], 'schema': 'public', 'table': 'null_fixture', 'columns': ['id', 'label'],
                          'transforms': ['none', 'empty_to_null'], 'compareTarget': True}
            null_status, null_result = request(base, 'POST', '/api/local/target/check-values', json.dumps(null_check).encode(), {'Content-Type': 'application/json'})
            if null_status != 200 or [row['status'] for row in null_result['comparison']['examples']] != ['conforming', 'conflicting', 'conflicting', 'absent']:
                raise RuntimeError('Comparaison NULL et chaîne vide incorrecte')
            null_check['transforms'] = ['none', 'trim_empty_to_null']
            null_status, null_result = request(base, 'POST', '/api/local/target/check-values', json.dumps(null_check).encode(), {'Content-Type': 'application/json'})
            if null_status != 200 or null_result['comparison']['examples'][2]['differingColumns'] != ['label']:
                raise RuntimeError('Comparaison après trim puis NULL incorrecte')
            null_revision_request = {'sourceId': null_source['id'], 'sourceSha256': null_source['sha256'], 'schema': 'public', 'table': 'null_fixture',
                                     'columns': ['id', 'label'], 'transforms': ['none', 'trim_empty_to_null'], 'rejectThreshold': 4, 'key': primary_key('null_fixture', 'id')}
            null_status, null_revision = request(base, 'POST', '/api/local/revisions', json.dumps(null_revision_request).encode(), {'Content-Type': 'application/json'})
            if null_status != 201 or null_revision['configuration']['transforms'] != ['none', 'trim_empty_to_null']:
                raise RuntimeError('Révision avec transformation NULL non enregistrée')
            null_check.update({'compareTarget': False, 'createReport': True, 'rejectThreshold': 4, 'revisionId': null_revision['id'], 'key': null_revision_request['key']})
            null_status, null_report = request(base, 'POST', '/api/local/target/check-values', json.dumps(null_check).encode(), {'Content-Type': 'application/json'})
            if null_status != 200 or null_report['report']['configuration']['transforms'] != ['none', 'trim_empty_to_null']:
                raise RuntimeError('Rapport avec transformation NULL incorrect')
            null_check.update({'compareTarget': True, 'createReport': False, 'revisionId': None, 'key': None})
            null_check['transforms'] = ['empty_to_null', 'none']
            null_status, null_result = request(base, 'POST', '/api/local/target/check-values', json.dumps(null_check).encode(), {'Content-Type': 'application/json'})
            if null_status != 422 or null_result.get('error') != 'null_transform_incompatible':
                raise RuntimeError('Transformation NULL acceptée sur une clé entière')
            null_check.update({'table': 'compare_fixture', 'columns': ['id', 'name'], 'transforms': ['none', 'empty_to_null']})
            null_status, null_result = request(base, 'POST', '/api/local/target/check-values', json.dumps(null_check).encode(), {'Content-Type': 'application/json'})
            if null_status != 422 or null_result.get('error') != 'null_transform_incompatible':
                raise RuntimeError('Transformation NULL acceptée sur une colonne obligatoire')
            print('OK Vide, espaces et NULL distingués dans la comparaison cible')
            case_csv = 'code;label\n É ;NFC\né;autre\n OTHER ;ancien\n'.encode('utf-8')
            case_body = (f'--{boundary}\r\nContent-Disposition: form-data; name="delimiter"\r\n\r\n;\r\n'
                         f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="case.csv"\r\n'
                         'Content-Type: text/csv\r\n\r\n').encode() + case_csv + f'\r\n--{boundary}--\r\n'.encode()
            case_status, case_source = request(base, 'POST', '/api/local/sources', case_body, {'Content-Type': 'multipart/form-data; boundary=' + boundary})
            if case_status != 201:
                raise RuntimeError('Import du scénario de casse refusé')
            case_revision_data = {'sourceId': case_source['id'], 'sourceSha256': case_source['sha256'], 'schema': 'public', 'table': 'text_key_fixture',
                                  'columns': ['code', 'label'], 'transforms': ['trim_lower', 'none'], 'rejectThreshold': 2, 'key': primary_key('text_key_fixture', 'code')}
            case_status, case_revision = request(base, 'POST', '/api/local/revisions', json.dumps(case_revision_data).encode(), {'Content-Type': 'application/json'})
            if case_status != 201 or not all(case_revision.get('runtime', {}).get(key) for key in ('implementation', 'python', 'unicode')) or not all(len(value) == 64 for value in case_revision['engine'].values()):
                raise RuntimeError('Révision avec casse refusée')
            case_check = {'sourceId': case_source['id'], 'schema': 'public', 'table': 'text_key_fixture', 'columns': ['code', 'label'],
                          'transforms': ['trim_lower', 'none'], 'createReport': True, 'rejectThreshold': 2, 'revisionId': case_revision['id'], 'key': case_revision_data['key']}
            case_status, case_result = request(base, 'POST', '/api/local/target/check-values', json.dumps(case_check).encode(), {'Content-Type': 'application/json'})
            if case_status != 200:
                raise RuntimeError(f'Simulation avec casse refusée : HTTP {case_status}, {case_result}')
            case_report = case_result['report']
            if {item['code']: item['status'] for item in case_report['controlCoverage']['controls']}.get('runtime') != 'performed':
                raise RuntimeError('Contrôle de runtime Unicode absent du périmètre')
            if (case_report['key']['duplicateRows'] != 2 or case_report['comparison']['conforming'] != 1
                    or case_report['comparison']['excluded'] != 2 or case_report['configuration']['transforms'] != ['trim_lower', 'none']
                    or case_report['runtime'] != case_revision['runtime'] or case_report['engine'] != case_revision['engine']):
                raise RuntimeError('Résultat de casse ou doublons transformés incorrect')
            case_report_path = Path(temp) / 'reports' / case_report['id'].replace('-', '') / 'report.json'
            case_preconditions = '/api/local/reports/' + case_report['id'] + '/check-preconditions'
            pre_status, pre_result = request(base, 'POST', case_preconditions)
            if pre_status != 200 or pre_result['engine'] != 'unchanged' or pre_result['runtime'] != 'unchanged' or pre_result['overall'] != 'no_change_detected':
                raise RuntimeError('Préconditions moteur du rapport incorrectes')
            altered_report = json.loads(case_report_path.read_text(encoding='utf-8'))
            altered_report['engine']['csvCandidate'] = '0' * 64
            case_report_path.write_text(json.dumps(altered_report), encoding='utf-8')
            pre_status, pre_result = request(base, 'POST', case_preconditions)
            if pre_status != 200 or pre_result['engine'] != 'changed' or pre_result['overall'] != 'new_report_required':
                raise RuntimeError('Changement du moteur non détecté dans le rapport')
            altered_report = json.loads(json.dumps(case_report))
            altered_report['runtime']['unicode'] = '0.0.0'
            case_report_path.write_text(json.dumps(altered_report), encoding='utf-8')
            pre_status, pre_result = request(base, 'POST', case_preconditions)
            if pre_status != 200 or pre_result['runtime'] != 'changed' or pre_result['overall'] != 'new_report_required':
                raise RuntimeError('Changement du runtime non détecté dans le rapport')
            case_report_path.write_text(json.dumps(case_report), encoding='utf-8')
            print('OK Préconditions du rapport : moteur et runtime vérifiés séparément')
            case_revision_path = Path(temp) / 'revisions' / case_revision['id'].replace('-', '') / 'revision.json'
            changed_runtime = json.loads(case_revision_path.read_text(encoding='utf-8'))
            changed_runtime['runtime']['unicode'] = '0.0.0'
            case_revision_path.write_text(json.dumps(changed_runtime), encoding='utf-8')
            case_status, case_error = request(base, 'POST', '/api/local/target/check-values', json.dumps(case_check).encode(), {'Content-Type': 'application/json'})
            if case_status != 409 or case_error.get('error') != 'revision_runtime_mismatch':
                raise RuntimeError('Changement de runtime non refusé')
            changed_runtime['runtime'] = None
            case_revision_path.write_text(json.dumps(changed_runtime), encoding='utf-8')
            case_status, case_error = request(base, 'POST', '/api/local/target/check-values', json.dumps(case_check).encode(), {'Content-Type': 'application/json'})
            if case_status != 409 or case_error.get('error') != 'revision_runtime_missing':
                raise RuntimeError('Ancienne révision sans runtime non refusée')
            case_revision_path.write_text(json.dumps(case_revision), encoding='utf-8')
            print('OK Runtime Unicode vérifié ; version modifiée ou absente refusée')
            changed_engine = json.loads(case_revision_path.read_text(encoding='utf-8'))
            changed_engine['engine']['csvCandidate'] = '0' * 64
            case_revision_path.write_text(json.dumps(changed_engine), encoding='utf-8')
            case_status, case_error = request(base, 'POST', '/api/local/target/check-values', json.dumps(case_check).encode(), {'Content-Type': 'application/json'})
            if case_status != 409 or case_error.get('error') != 'revision_engine_mismatch':
                raise RuntimeError('Empreinte du moteur différente non refusée')
            changed_engine['engine'] = None
            case_revision_path.write_text(json.dumps(changed_engine), encoding='utf-8')
            case_status, case_error = request(base, 'POST', '/api/local/target/check-values', json.dumps(case_check).encode(), {'Content-Type': 'application/json'})
            if case_status != 409 or case_error.get('error') != 'revision_engine_missing':
                raise RuntimeError('Ancienne révision sans empreinte non refusée')
            case_revision_path.write_text(json.dumps(case_revision), encoding='utf-8')
            print('OK Empreintes du moteur vérifiées ; changement ou absence refusés')
            case_check.update({'transforms': ['trim_upper', 'none']})
            case_status, _ = request(base, 'POST', '/api/local/target/check-values', json.dumps(case_check).encode(), {'Content-Type': 'application/json'})
            if case_status != 409:
                raise RuntimeError('Changement de casse accepté dans une révision figée')
            print('OK Casse Unicode explicite, doublons et comparaison sous révision figée')
            large_csv = ('id,name\n' + ''.join(f'{n},autre\n' for n in range(1, 61))
                         + ''.join(f'invalide{n},valeur\n' for n in range(60)) + '1000,doublon\n' * 55).encode()
            large_body = (f'--{boundary}\r\nContent-Disposition: form-data; name="delimiter"\r\n\r\n,\r\n'
                          f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="rejections.csv"\r\n'
                          'Content-Type: text/csv\r\n\r\n').encode() + large_csv + f'\r\n--{boundary}--\r\n'.encode()
            large_status, large_source = request(base, 'POST', '/api/local/sources', large_body, {'Content-Type': 'multipart/form-data; boundary=' + boundary})
            if large_status != 201:
                raise RuntimeError('Import du scénario de rejets multiples refusé')
            large_request = {'sourceId': large_source['id'], 'schema': 'public', 'table': 'rejections_fixture', 'columns': ['id', 'name'], 'createReport': True, 'rejectThreshold': 175}
            large_status, large_result = request(base, 'POST', '/api/local/target/check-values', json.dumps(large_request).encode(), {'Content-Type': 'application/json'})
            if large_status != 200:
                raise RuntimeError(f'Rapport des rejets multiples refusé : HTTP {large_status}, {large_result}')
            large_report = large_result['report']; detail_path = '/api/local/reports/' + large_report['id'] + '/rejections'
            detail_status, detail_result = request(base, 'GET', detail_path)
            if (detail_status != 200 or len(detail_result) != 175 or large_report['rejectionDetails']['rejectedRows'] != 175
                    or len({item['logicalNumber'] for item in detail_result}) != 175
                    or sum(item['code'] == 'target_conflict' for item in detail_result) != 60
                    or sum(item['code'] == 'integer_format' for item in detail_result) != 60
                    or sum(item['code'] == 'duplicate_key' for item in detail_result) != 55
                    or 'valeur_cible' in json.dumps(detail_result) or 'invalide0' in json.dumps(detail_result)):
                raise RuntimeError('Détails complets de rejets incorrects')
            detail_file = Path(temp) / 'reports' / large_report['id'].replace('-', '') / 'rejections.json'
            original_detail_bytes = detail_file.read_bytes()
            detail_file.write_text('[]', encoding='utf-8')
            detail_status, _ = request(base, 'GET', detail_path)
            if detail_status != 409:
                raise RuntimeError('Détails altérés acceptés')
            detail_file.write_bytes(original_detail_bytes)
            detail_status, _ = request(base, 'GET', detail_path, headers={'Origin': 'https://example.com'})
            if detail_status != 403:
                raise RuntimeError('Détails accessibles depuis une origine externe')
            print('OK 175 rejets complets au-delà des aperçus ; altération refusée')
            final = command('docker', 'exec', container, 'psql', '-X', '-A', '-t', '-U', 'postgres', '-c',
                            "SELECT string_agg(id::text || ':' || name, ',' ORDER BY id) FROM public.compare_fixture")
            if final != '1:Alice,2:Autre':
                raise RuntimeError('La cible de test a changé')
            print('OK La cible synthétique reste inchangée')
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            process = subprocess.Popen(['dotnet', 'run', '--no-build', '--project', str(API), '--urls', base], cwd=ROOT, env=environment,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(150):
                if process.poll() is not None:
                    raise RuntimeError('L’API de test s’est arrêtée au redémarrage')
                try:
                    with urllib.request.urlopen(base + '/health/live', timeout=1):
                        break
                except (OSError, urllib.error.URLError):
                    time.sleep(.1)
            else:
                raise RuntimeError('L’API de test ne répond pas après redémarrage')
            status, restored = request(base, 'GET', '/api/local/reports/' + report['id'])
            if status != 200 or restored != report:
                raise RuntimeError('Le rapport ne survit pas au redémarrage')
            print('OK Rapport et configuration retrouvés après redémarrage')
            detail_status, restored_details = request(base, 'GET', detail_path)
            if detail_status != 200 or restored_details != detail_result:
                raise RuntimeError('Détails complets non retrouvés après redémarrage')
            print('OK Détails complets retrouvés après redémarrage')
            revision_status, fetched_revision = request(base, 'GET', revision_path)
            list_status, revision_list = request(base, 'GET', '/api/local/revisions')
            if revision_status != 200 or fetched_revision != revision or list_status != 200 or not any(item['id'] == revision['id'] for item in revision_list['revisions']):
                raise RuntimeError('Révision introuvable après redémarrage')
            print('OK Révision persistée et retrouvée dans la liste après redémarrage')
            status, listing = request(base, 'GET', '/api/local/reports')
            summaries = [item for item in listing['reports'] if item['id'] == report['id']]
            if status != 200 or len(summaries) != 1 or summaries[0]['sourceId'] != source['id'] or summaries[0]['table'] != 'compare_fixture' or summaries[0]['rejectThreshold'] != 4:
                raise RuntimeError('Le rapport enregistré est absent ou incorrect dans la liste')
            print('OK Rapport retrouvé dans la liste après redémarrage')
            source_path = Path(temp) / source['id'].replace('-', '') / 'source.csv'
            source_path.write_bytes(csv.replace(b'Alice', b'ALICE'))
            revision_status, changed_source = request(base, 'POST', '/api/local/revisions', json.dumps(revision_data).encode(), {'Content-Type': 'application/json'})
            if revision_status != 409 or changed_source.get('error') != 'source_integrity_failed':
                raise RuntimeError('Une révision a accepté une source altérée')
            print('OK Nouvelle révision refusée pour une source altérée')
            status, _ = request(base, 'GET', '/api/local/sources/' + source['id'])
            report_status, restored = request(base, 'GET', '/api/local/reports/' + report['id'])
            if status != 409 or report_status != 200 or restored != report:
                raise RuntimeError('Historique ou contrôle de source altérée incorrect')
            print('OK Source altérée refusée ; rapport historique conservé')
            expect_preconditions('changed', 'unchanged', 'new_report_required')
            source_path.unlink()
            expect_preconditions('missing', 'unchanged', 'new_report_required')
            print('OK Source altérée ou absente : nouvelle simulation nécessaire')
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            process = None
        print('Comparaison locale expérimentale ; aucune qualification de migration.')
    finally:
        if process and process.poll() is None:
            process.kill()
            process.wait()
        if container:
            subprocess.run(['docker', 'stop', container], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError, ValueError, KeyError) as error:
        print(f'ÉCHEC / NON CONCLUANT : {type(error).__name__} : {error}', file=sys.stderr)
        sys.exit(1)
