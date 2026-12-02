(() => {
  const closeMenus = () => {
    document.querySelectorAll('.material-maintenance[open]').forEach(menu => {
      menu.open = false;
    });
  };
  document.addEventListener('toggle', event => {
    const details = event.target;
    if (!details.matches?.('.material-maintenance') || !details.open) return;
    document.querySelectorAll('.material-maintenance[open]').forEach(other => {
      if (other !== details) other.open = false;
    });
    const menu = details.querySelector('.material-maintenance-menu');
    const trigger = details.querySelector('summary').getBoundingClientRect();
    const bounds = menu.getBoundingClientRect();
    const gap = 8;
    const width = document.documentElement.clientWidth;
    const height = document.documentElement.clientHeight;
    menu.style.left = `${Math.max(gap, Math.min(trigger.right - bounds.width, width - bounds.width - gap))}px`;
    const top = trigger.bottom + gap + bounds.height <= height
      ? trigger.bottom + gap : trigger.top - bounds.height - gap;
    menu.style.top = `${Math.max(gap, Math.min(top, height - bounds.height - gap))}px`;
  }, true);
  document.addEventListener('click', event => {
    if (!event.target.closest('.material-maintenance')) closeMenus();
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') closeMenus();
  });
  document.addEventListener('scroll', event => {
    if (!event.target.closest?.('.material-maintenance-menu')) closeMenus();
  }, true);
  window.addEventListener('resize', closeMenus);
  const modalElement = document.getElementById('oa-material-remove-modal');
  if (!modalElement) return;
  const cancel = modalElement.querySelector('[data-bs-dismiss="modal"]');
  const confirm = modalElement.querySelector('[data-material-remove-confirm]');
  const message = document.getElementById('oa-material-remove-message');
  let modal, activeForm, opener;

  const sameOriginParent = () => {
    try {
      const parent = window.parent;
      if (parent !== window && parent.location.origin === location.origin) return parent;
    } catch (_) { /* Cross-origin frames cannot access their parent. */ }
    return null;
  };
  modalElement.addEventListener('shown.bs.modal', () => cancel.focus());
  modalElement.addEventListener('hide.bs.modal', event => {
    if (confirm.disabled) event.preventDefault();
  });
  modalElement.addEventListener('hidden.bs.modal', () => {
    activeForm = null;
    opener?.focus({preventScroll: true});
  });
  document.addEventListener('submit', event => {
    const form = event.target.closest('[data-material-remove]');
    if (!form) return;
    event.preventDefault();
    if (activeForm) return;
    if (!window.Modal) {
      window.oaNotify?.('无法打开删除确认，请刷新页面后重试。', 'danger');
      return;
    }
    modal ??= new window.Modal(modalElement);
    activeForm = form;
    opener = form.closest('.material-maintenance')?.querySelector('summary');
    message.textContent = `确定删除${form.dataset.materialName}？删除后不再计入当前材料，原文件和历史记录将保留。`;
    closeMenus();
    modal.show();
  });
  confirm.addEventListener('click', async () => {
    if (!activeForm || confirm.disabled) return;
    cancel.disabled = confirm.disabled = true;
    const notifyParent = typeof sameOriginParent()?.oaNotify === 'function';
    const action = new URL(activeForm.action, location.href);
    if (notifyParent) action.searchParams.set('embed', '1');
    let result;
    try {
      const response = await fetch(action.href, {
        method: 'POST', credentials: 'same-origin', body: new FormData(activeForm),
      });
      result = await response.json().catch(() => ({}));
      if (!response.ok || !result.removed) {
        throw new Error(result.error || '删除失败，请确认当前节点及材料删除权限。');
      }
    } catch (error) {
      window.oaNotify?.(error.message, 'danger');
      cancel.disabled = confirm.disabled = false;
      confirm.focus();
      return;
    }
    const parent = sameOriginParent();
    if (notifyParent) parent?.oaNotify?.(result.message, 'success');
    if (notifyParent && parent?.document.querySelector('.oa-inbox')) {
      parent.document.dispatchEvent(new parent.CustomEvent('oa-upload-complete'));
    }
    const url = new URL(location.href);
    url.searchParams.delete('document');
    if (!notifyParent) url.searchParams.delete('embed');
    location.replace(url.href);
  });
})();
