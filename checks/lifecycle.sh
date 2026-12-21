set -euo pipefail
source_db=tt_lifecycle_source
clone_db=tt_lifecycle_clone
run() {
  docker run --rm -i --network host \
    -e HOST=127.0.0.1 -e PORT=5432 -e USER=odoo -e PASSWORD=odoo -e TT_STAGE \
    -v "$PWD:/mnt/extra-addons:ro" -v tt-payroll-lifecycle-data:/var/lib/odoo \
    public.ecr.aws/docker/library/odoo:19.0 "$@"
}
check() {
  export TT_STAGE="$1"
  run odoo shell -d "$2" --no-http < checks/lifecycle_fixture.py 2>&1 | tee lifecycle-stage.log
  grep -Fq "LIFECYCLE_PASS $1" lifecycle-stage.log
}
install() {
  run odoo -d "$1" -i "$2" --without-demo=all --stop-after-init
}
install "$source_db" spx_tt_payroll_app,spx_tt_payroll_account
check seed "$source_db"
db() {
  run /usr/bin/odoo db --db_host=127.0.0.1 --db_port=5432 --db_user=odoo --db_password=odoo "$@"
}
db dump "$source_db" /var/lib/odoo/lifecycle.zip
check keep "$source_db"
check hidden "$source_db"
install "$source_db" spx_tt_payroll_app
check reopened "$source_db"
db load "$clone_db" /var/lib/odoo/lifecycle.zip
check restored "$clone_db"
check archive "$clone_db"
check erase "$clone_db"
check erased "$clone_db"
install "$clone_db" spx_tt_payroll_app
check clean_install "$clone_db"
check recover "$clone_db"
check recovered "$clone_db"
check reopened "$source_db"
install tt_lifecycle_empty spx_tt_payroll_app
check read_portable tt_lifecycle_empty
