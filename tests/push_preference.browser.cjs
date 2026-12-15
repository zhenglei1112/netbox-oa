const {chromium}=require(process.env.PLAYWRIGHT_MODULE || "playwright");
const html=require("child_process").execFileSync(".venv/Scripts/python.exe",["-X","utf8","-c",`
import os,django
os.environ["DJANGO_SETTINGS_MODULE"]="tests.settings"
django.setup()
from django.template.loader import render_to_string
from django.forms.renderers import DjangoTemplates
from pathlib import Path
from netbox_oa.maintenance_forms import MaintenancePushPreferenceForm
from netbox_oa.models import MaintenancePushPreference
renderer = DjangoTemplates()
templates = Path(os.environ["NETBOX_SOURCE"]) / "netbox/templates"
renderer.engine.engine.dirs.insert(0, templates)
assert Path(renderer.get_template("django/forms/widgets/input.html").origin.name).is_relative_to(templates)
form = MaintenancePushPreferenceForm(
    instance=MaintenancePushPreference(bark_device_key="ABC"), renderer=renderer
)
print(render_to_string("netbox_oa/maintenance/push_preference.html", {"form": form}))
`],{encoding:"utf8"});
(async()=>{
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || "msedge",headless:true});
try{
const page=await browser.newPage({viewport:{width:840,height:340}});

const css = ["netbox-external.css","netbox.css"].map(file =>
    require("node:fs").readFileSync(process.env.NETBOX_SOURCE + "/netbox/project-static/dist/" + file, "utf8")
).join("\n");
await page.setContent('<!DOCTYPE html><style>'+css+'</style><div class="container-fluid">'+html+'</div>');
const assert = require("node:assert/strict");
assert.equal(await page.locator('input[name=push_provider].form-control').count(), 0);
assert.equal(await page.locator('input[name=push_provider]:checked').inputValue(), "bark");
const server = page.locator('input[type=url][name=hotify_server_url]');
const address = "https://hotify.example.com:8443";
await page.locator('input[value=hotify]').check();
await server.fill(address);
await page.locator('input[value=bark]').check();
assert.equal(await server.isVisible(), false);
for(const width of [1440, 768, 375, 320]){
    await page.setViewportSize({width,height:480});
    const left = async () => (await page.locator("#id_enabled").boundingBox()).x;
    const initial = await left();
    for(const provider of ["bark","hotify","bark"]){
        await page.locator('input[name=push_provider][value='+provider+']').check({timeout:3000});
        const rows = await page.locator("input[name=push_provider]").evaluateAll(inputs=>inputs.map(input=>{
            const box=input.getBoundingClientRect();
            const span=input.labels[0].querySelector("span");
            const text=span.getBoundingClientRect();
            return {x:box.x,y:box.y,w:box.width,h:box.height,gap:text.left-box.right,
                right:text.right,center:text.y+text.height/2,lines:text.height/parseFloat(getComputedStyle(span).lineHeight)};
        }));
        console.log(width,provider,JSON.stringify(rows));
        for(const r of rows){
            assert.equal(r.w,r.h);
            assert.ok(r.gap>0 && r.right<=width && r.lines<1.1);
            assert.ok(Math.abs(r.y+r.h/2-r.center)<1);
        }
        if(width>=375) assert.equal(rows[0].y,rows[1].y);
        if(rows[0].y===rows[1].y) assert.ok(rows[0].right<rows[1].x);
        assert.equal(await left(),initial);
        assert.equal(await page.locator("#id_bark_device_key").isVisible(),provider==="bark");
        assert.equal(await page.locator("#id_hotify_device_uuid").isVisible(),provider==="hotify");
        assert.equal(await server.isVisible(), provider === "hotify");
        assert.equal(await server.inputValue(), address);
    }
}
}finally{await browser.close()}
})()
