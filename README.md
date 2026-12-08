# La Suite Menshen: the Token Exchange server.

## Using Menshen

- Documentation:
  - Integration with LaSuite services [docs/lasuite](./docs/la-suite.md)
  - Using the Python client [src/client/README](./src/client/README.md)
  - Prometheus metrics [docs/metrics](./docs/metrics.md)

## Local Development (for contributors)

Run Menshen locally for development and testing.

> [!WARNING]
> This setup is intended **for development and testing only**.

### Prerequisites

- Docker
- Docker Compose
- GNU Make
- Curl
- [uv](https://docs.astral.sh/uv/) (for the client)

If you plan to work on the Helm chart, you should also be able to run a local
Kubernetes cluster. This requires extra dependencies:

- [mkcert](https://github.com/FiloSottile/mkcert), required by
  `make build-k8s-cluster` (Firefox also needs `certutil`, from the NSS tools,
  to trust the local CA)
- [`kubectl`](https://kubernetes.io/fr/docs/tasks/tools/install-kubectl/)
- [Kind](https://kind.sigs.k8s.io/)
- [Helm](https://helm.sh/docs/intro/install)
- [Helmfile](https://github.com/helmfile/helmfile)
- [Tilt](https://tilt.dev/)

Verify installation:

```bash
docker -v
docker compose version
```

> If you encounter permission errors, you may need to use `sudo`, or add your
> user to the `docker` group.

### Bootstrap the project

The easiest way to start is using GNU Make:

```bash
make bootstrap
```

This builds the Menshen and playground containers, installs dependencies, runs
database migrations, and creates demo fixtures and Menshen's super user.

It is recommended to run this command after pulling new code.

Start services:

```bash
make run
```

As Menshen is a headless API server, once up only the admin console is
available at: <http://localhost:8071/admin>

Default credentials (development only):

```md
username: admin
password: admin
```

### Django admin

To access the Django administration console, you should create a superuser
first using:

```bash
make superuser
```

> If you have setup the project locally using the `make bootstrap` command,
> trying to create a new super user should fail as it already exists.

### Tests & Linting

```bash
make test
make lint
```

### Working on the Helm chart

If you plan to work on the Helm chart, please consider installing optional
dependencies first (see _Prerequisites_ sub-section). Once ready, you can
bootstrap a local Kubernetes cluster using the following command:

```bash
make build-k8s-cluster
```

This rule will run a script that uses `mkcert` to create a local certificate
authority (trusted by your system and browsers) and a certificate for
"127.0.0.1.nip.io" sub-domains, then builds a local Kubernetes cluster using
Kind.

Once it's done (and your cluster is up), you can start working using Tilt:

```bash
make k8s-dev  # or "tilt up"
```

This will initialize and check the helmfile (and related resources), build
Docker images to publish them to the local registry, and apply the Helm chart
and its dependencies to the local Kubernetes cluster (in the `menshen`
namespace).

If you update the helmfile, the service Docker image, backend sources or any
Chart resource, Tilt will synchronize everything with your runnings pods and
configurations.

Keycloak (<https://menshen-keycloak.127.0.0.1.nip.io>, `admin` / `pass`) uses
the same realm as the docker compose environment (`docker/auth/realm.json`). It
is imported every time Keycloak starts: changes made in its admin console are
lost when its pod restarts.

To also deploy a local Prometheus and Grafana, use `make k8s-dev-monitoring`
instead (see [Prometheus metrics](docs/metrics.md#testing-locally)).

To stop working, quit Tilt then run `make k8s-stop`: it removes the Tilt
resources and stops the cluster containers (`suite-control-plane` and
`kind-registry`). The cluster is shared by the La Suite projects created with
the same script: stopping it stops their pods too. Start it again with
`make k8s-start`, then `make k8s-dev`.

Happy coding!

### Playground: a demo for Menshen

Menshen's repository offers a playground that can be used for demonstration
purpose and serves as an example integration for source and target services
using an authorization server to share their resources.

If you have already run the `make bootstrap` command, demo fixtures should
already have been created to use the playground. If not, you can create basic
demo fixtures using the eponym command:

```bash
make demo
```

Demo fixtures also configure La Suite services for
[Find](https://github.com/suitenumerique/find).

Service providers registered in Menshen:

| Service | Client ID | Client secret  |
| ------- | --------- | -------------- |
| Find    | `find`    | `find-secret`  |
| Docs    | `docs`    | `docs-secret`  |
| Drive   | `drive`   | `drive-secret` |

Docs and Drive get the granted scopes using action scopes (an
action scope must be requested alone, e.g. `scope=action:search-find-docs`):

| Source | Target | Action scope                | Granted scope        |
| ------ | ------ | --------------------------- | -------------------- |
| Docs   | Find   | `action:search-find-docs`   | `find:docs:search`   |
| Docs   | Find   | `action:delete-find-docs`   | `find:docs:delete`   |
| Drive  | Find   | `action:search-find-drive`  | `find:drive:search`  |
| Drive  | Find   | `action:delete-find-drive`  | `find:drive:delete`  |

Keycloak clients (they add `menshen` to their access tokens' audience, which
Keycloak requires for Menshen to introspect them):

| Client ID | Client secret       | Redirect URIs                                            |
| --------- | ------------------- | -------------------------------------------------------- |
| `docs`    | `docs-oidc-secret`  | `http://localhost:*`, `http://docs.lasuite.localhost:*`  |
| `drive`   | `drive-oidc-secret` | `http://localhost:*`, `http://drive.lasuite.localhost:*` |

You can start the playground using the dedicated command:

```bash
make run-playground
```

This should fire up two new services:

- `playground-source` available at: <http://source.localhost:8072>
- `playground-target` available at: <http://target.localhost:8073>

You can login from the source or target services using the "login" button in
the page header. Once clicked, you should be redirected to the Keycloak service
that is used as the identity provider for our development environment. The test
user credentials are:

```md
username: menshen
password: menshen
```

Once connected, you should be redirected to the original service.

> If you click the login button of the second service, due to our silent login
> configuration, you will not be prompted again for your credentials and will
> be automatically redirected to this second service and logged in.

In this playground scenario, the source service (a meeting recording service)
will use the target service (a drive) as a backup for its recordings. When
starting both services, once logged in, the target service should be empty (no
files stored for your account), and multiple recordings should pre-exist in the
source service.

If you click the "Backup" button from the source service main view, a success
flash message should appear on top of the page, and a new file should have been
created and is now listed in the target service.

Behind the scene, the source service uses the target service resource server
API to backup recordings using an exchanged token generated by Menshen 😎

#### ProConnect flavor

We've also integrated a ProConnect playground flavor in the project to test the
ProConnect integration with menshen and other services.

Before running the playground, you need to create client ids and secrets for
the following services using the [dedicated
back-office](https://partenaires.proconnect.gouv.fr):

- menshen:
  - Callback URL: http://localhost:8071/callback/
  - Logout URL: http://localhost:8072
- playground:source:
  - Callback URL: http://source.localhost:8072/callback/
  - Logout URL: http://source.localhost:8072
- playground:target
  - Callback URL: http://target.localhost:8073/callback/
  - Logout URL: http://target.localhost:8073

And fill the
[./env.d/development/proconnect.local](./env.d/development/proconnect.local)
environment file with created credentials.

To bootstrap this flavor, you should stop the playground if it's already
running and bootstrap required dependencies using:

```sh
make post-bootstrap-pc
```

And then fire up this new playground using:

```sh
make run-playground-pc
```

And if you need to work on this playground flavor to improve it, you may run
the watcher:

```sh
make watch-pc
```

💡 Note that you won't be able to run both the "standard" playground and its
ProConnect flavor on purpose due to local host port conflicts. Remember to stop
the normal playground first using the `make stop` target.

#### Hacking with the playground

If you intend to improve or adapt the playground, we invite you to activate
docker compose watch-mode using:

```sh
make watch
```

This will copy modified service sources and restart it automatically. It will
also rebuild the service container if you update dependencies or the service's
Dockerfile.

#### Running playground end-to-end tests

To make sure your development did not break the playground, you may run
end-to-end tests using Playwright:

```sh
make test-e2e
```

If you need to run `playwright` custom command, there is a docker wrapper for that:

```sh
bin/playwright --help
```

Example command to show a test trace:

```sh
bin/playwright show-trace \
    src/e2e/test-results/tests-test-keycloak-py-test-playground-source-to-target-flow-chromium/trace.zip
```

> This will fire up the Playwright trace server at
> [localhost:3000](http://localhost:3000)

### More Make targets

To check all available Make rules:

```bash
make help
```

## License 📝

This work is released under the MIT License (see
[LICENSE](https://github.com/suitenumerique/menshen/blob/main/LICENSE)).

While this project is a public-driven initiative, our license choice is an
invitation for private sector actors to use, sell and contribute to it.
