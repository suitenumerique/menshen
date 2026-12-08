load('ext://uibutton', 'cmd_button', 'bool_input', 'location')

# =========================================================
# Options
# =========================================================

# Deploy a local Prometheus and Grafana: tilt up -- --monitoring
config.define_bool('monitoring', usage='deploy Prometheus and Grafana')
# config.parse() takes over the command line: keep `tilt up <resource>` working
config.define_string_list('resources', args=True)
cfg = config.parse()
config.set_enabled_resources(cfg.get('resources', []))
monitoring = cfg.get('monitoring', False)

# Reload configuration and apply it when the Helm Chart is changed
watch_file('./src/helm/')
# The Keycloak realm, shared with the docker compose environment
watch_file('./docker/auth/realm.json')

# =========================================================
# Images build
# =========================================================

docker_build(
    'localhost:5001/menshen:backend-development',
    context='.',
    dockerfile='./src/backend/Dockerfile',
    only=[
      './src/backend',
      './docker',
    ],
    target = 'backend-production',
    build_args={'DOCKER_USER': '1000:1000'},
    live_update=[
        sync(
            './src/backend',
            '/app'
        ),
        run(
            'uv sync',
            trigger=['./src/backend/uv.lock']
        )
    ]
)

# =========================================================
# Resources
# =========================================================

k8s_resource(
    'menshen-backend-migrate',
    resource_deps=['dev-backend-postgres']
)

k8s_resource(
    'menshen-backend-createsuperuser',
    resource_deps=['menshen-backend-migrate']
)

# Development only: create the demo services and rules
k8s_resource(
    'menshen-backend-create-demo',
    resource_deps=['menshen-backend-migrate']
)

k8s_resource(
    'dev-keycloak',
    links=[link('https://menshen-keycloak.127.0.0.1.nip.io', 'Keycloak')]
)

k8s_resource(
    'menshen-backend',
    resource_deps=[
        'menshen-backend-migrate',
        'dev-backend-redis',
        'dev-keycloak',
        'dev-backend-postgres'
    ]
)

# Use Helmfile command to generate the Chart manifest
helmfile_options = '--state-values-set monitoring.enabled=true' if monitoring else ''
k8s_yaml(
  local('cd ./src/helm && helmfile -n menshen -e dev %s template .' % helmfile_options)
)

# =========================================================
# Monitoring
# =========================================================

if monitoring:
    chart_version = read_yaml('./src/helm/env.d/dev/monitoring.yaml')['monitoring']['chartVersion']

    # A resource rather than a local() call: it only runs once Tilt has accepted
    # the Kubernetes context. The CRDs are too large for a client-side apply.
    local_resource(
        'monitoring-crds',
        cmd='''
set -eu
CRDS="$(mktemp)"
trap 'rm -f "$CRDS"' EXIT
helm show crds kube-prometheus-stack \\
    --repo https://prometheus-community.github.io/helm-charts \\
    --version %s > "$CRDS"
kubectl apply --server-side --force-conflicts -f "$CRDS"
kubectl wait --for=condition=established --timeout=60s -f "$CRDS"
''' % chart_version,
        labels=['monitoring']
    )

    k8s_resource(
        'dev-monitoring-operator',
        resource_deps=['monitoring-crds'],
        labels=['monitoring']
    )

    # Custom resources: left uncategorized, they would be applied before their CRDs
    k8s_resource(
        new_name='dev-monitoring-prometheus',
        objects=[
            'dev-monitoring-prometheus:prometheus',
            'menshen-backend:servicemonitor',
        ],
        resource_deps=['dev-monitoring-operator'],
        pod_readiness='ignore',
        links=[link('https://menshen-prometheus.127.0.0.1.nip.io', 'Prometheus')],
        labels=['monitoring']
    )

    k8s_resource(
        'dev-monitoring-grafana',
        links=[link('https://menshen-grafana.127.0.0.1.nip.io', 'Grafana')],
        labels=['monitoring']
    )

    # Generate traffic to feed the dashboard, until the resource is disabled
    local_resource(
        'seed-metrics',
        serve_cmd='make k8s-dev-seed-metrics',
        trigger_mode=TRIGGER_MODE_MANUAL,
        auto_init=False,
        resource_deps=['menshen-backend', 'menshen-backend-create-demo', 'dev-keycloak'],
        labels=['monitoring']
    )

# =========================================================
# Custom UI
# =========================================================

#
# Make migrations from the UI
#
migration = '''
set -eu
# get k8s pod name from tilt resource name
POD_NAME="$(tilt get kubernetesdiscovery menshen-backend -ojsonpath='{.status.pods[0].name}')"
kubectl -n menshen exec "$POD_NAME" -- uv run python manage.py makemigrations
'''
cmd_button('Make migration',
           argv=['sh', '-c', migration],
           resource='menshen-backend',
           icon_name='developer_board',
           text='Run makemigration',
)

#
# Migrate from the UI
#
pod_migrate = '''
set -eu
# get k8s pod name from tilt resource name
POD_NAME="$(tilt get kubernetesdiscovery menshen-backend -ojsonpath='{.status.pods[0].name}')"
kubectl -n menshen exec "$POD_NAME" -- uv run python manage.py migrate --no-input
'''
cmd_button('Migrate db',
           argv=['sh', '-c', pod_migrate],
           resource='menshen-backend',
           icon_name='developer_board',
           text='Run database migration',
)
