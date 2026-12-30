mkdir -p raw
for q in df k8;do
 ck/bin/checkov --skip-download --framework dockerfile kubernetes -d inputs/$q -o json >raw/$q.ck 2>raw/$q.err &
 trivy config --skip-check-update --misconfig-scanners dockerfile,kubernetes -f json inputs/$q >raw/$q.tr 2>raw/$q.log &
done
wait
