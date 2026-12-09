(() => {
  const form=document.getElementById('staff-form'), notice=document.getElementById('notice');
  form.addEventListener('submit',async event=>{
    event.preventDefault(); const button=document.getElementById('submit');button.disabled=true;notice.textContent='Signing in…';
    try {
      const response=await fetch('/staff/api/login',{method:'POST',headers:{'Content-Type':'application/json'},credentials:'same-origin',body:JSON.stringify({username:document.getElementById('username').value,password:document.getElementById('password').value})});
      if(!response.ok) throw new Error();
      const result=await response.json();
      if(!['/admin','/maintenance'].includes(result.destination)) throw new Error();
      window.location.assign(result.destination);
    } catch {notice.textContent='Unable to sign in. Check your details and try again.';} finally {button.disabled=false;document.getElementById('password').value='';}
  });
})();
