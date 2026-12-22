"use strict";

// 신청 확인은 별도 대화상자로 열어 목록을 새로 읽을 때도 미리듣기가 끊기지 않게 한다.
class SongReview {
    constructor(view) {
        this.view=view;
        this.dialog=document.getElementById("songReview");
        this.badge=document.getElementById("reviewBadge");
        this.content=this.dialog.querySelector(".review-list");
        this.message=this.dialog.querySelector(".review-note");
        this.later=this.dialog.querySelector(".review-later");
        this.later.onclick=()=>this.dialog.close();
        this.dialog.oncancel=e=>{if(this.saving)e.preventDefault()};
        this.dialog.onclose=()=>{this.request=null;this.stop();this.content.replaceChildren()};
        window.addEventListener("pagehide",()=>this.stop());
        this.badge.onclick=()=>{
            if(this.pending.length===1)this.open(this.pending[0]);
            else this.view.openPanel("requests");
        };
    }
    update(state){
        this.pending=state.requests.filter(r=>r.processing_state==="awaiting_confirmation");
        // 아직 결정하지 않은 신청 수만 표시하고 접근성 이름에는 실제 건수를 유지한다.
        const count=this.pending.length;
        if(this.badgeCount!==count){
            this.badgeCount=count;
            this.badge.hidden=count===0;
            this.badge.querySelector("span").textContent=count>99?"99+":count?String(count):"";
            this.badge.title="중복 확인 대기 "+count+"건";
            this.badge.setAttribute("aria-label",this.badge.title);
        }
        if(this.request&&!this.saving&&!this.pending.some(r=>r.request_id===this.request.request_id)){
            this.dialog.close();
        }
    }
    stop(){
        if(!this.preview)return;
        const {audio,button,main,onplay}=this.preview;
        this.preview=null;
        main?.removeEventListener("play",onplay);
        audio.pause();audio.removeAttribute("src");audio.load();
        button.textContent="▶ 미리듣기";
        button.setAttribute("aria-pressed","false");
    }
    listen(button,url){
        const same=this.preview?.button===button;
        this.stop();
        if(same)return;
        const view=this.view, main=view.session?.audio;
        if(view.autoJob||view.audioTransition||view.session?.playPending){
            this.message.textContent="재생 전환이 끝나면 다시 눌러 주세요.";return;
        }
        // 비교를 열기만 하면 재생은 유지한다. 미리듣기를 눌렀을 때만 기존 일시정지를 사용한다.
        if(main&&!main.paused&&!view.session.terminal)view.toggleAudio();
        if(main&&!main.paused){this.message.textContent="현재 곡을 일시정지한 뒤 다시 눌러 주세요.";return}
        const audio=new Audio(url),onplay=()=>this.stop();
        main?.addEventListener("play",onplay,{once:true});
        this.preview={audio,button,main,onplay};
        audio.volume=Math.min(.5,Math.max(0,view.volume/200));
        audio.muted=view.muted||view.volume===0;
        button.textContent="■ 정지";button.setAttribute("aria-pressed","true");
        this.message.textContent=audio.muted?"현재 음소거 상태입니다.":"미리듣기는 최대 30초입니다. 기존 곡은 재생 버튼으로 이어 들을 수 있습니다.";
        const finish=()=>{if(this.preview?.audio===audio)this.stop()};
        audio.onended=finish;
        audio.ontimeupdate=()=>{if(audio.currentTime>=30)finish()};
        audio.play().catch(()=>{
            if(this.preview?.audio!==audio)return;
            finish();this.message.textContent="미리듣기를 시작할 수 없습니다. 신청 상태를 다시 확인하세요.";
        });
    }
    button(text,klass,click){
        const button=create("button",klass,text);
        button.type="button";button.onclick=click;
        return button;
    }
    card(track,url,existing){
        const card=create("article","review-card");
        const head=create("div","review-top");
        head.append(create("span","",existing?"기존 보관곡":"신청한 곡"));
        if(existing){
            const label=track.kind==="identical_file"?"파일 일치":"지문 유사도 "+(track.score*100).toFixed(1)+"%";
            head.append(create("span","review-score",label));
        }
        const artist=[track.artist||"가수 정보 없음",track.duration?formatTime(track.duration):""].filter(Boolean).join(" · ");
        card.append(head,create("strong","",track.title),create("div","review-artist",artist));
        const actions=create("div","review-actions");
        if(url){
            const listen=this.button("▶ 미리듣기","review-listen",()=>this.listen(listen,url));
            listen.setAttribute("aria-pressed","false");actions.append(listen);
        }
        if(existing)actions.append(this.button("이 보관곡 사용","review-use",()=>this.save("same",track.song_id)));
        card.append(actions);this.content.append(card);
    }
    async open(row){
        if(this.dialog.open||this.saving)return;
        this.request=row;
        this.content.replaceChildren();
        this.message.textContent="신청 음원과 보관곡을 비교하고 있습니다…";
        this.dialog.showModal();this.dialog.scrollTop=0;
        try{
            const info=await this.view.provider.readReview(row.request_id);
            if(this.request!==row||!this.dialog.open)return;
            this.info=info;
            this.card(info,info.unavailable?null:'/api/requests/'+encodeURIComponent(info.request_id)+'/preview',false);
            for(const candidate of info.candidates){
                this.card(candidate,'/api/songs/'+encodeURIComponent(candidate.song_id)+'/audio',true);
            }
            const actions=create("div","review-end");
            if(!info.unavailable)actions.append(this.button("별도 음원으로 등록","review-new",()=>this.save("different")));
            actions.append(this.button("신청 취소","review-cancel",()=>this.save("cancel")));
            this.content.append(actions);
            this.message.textContent=info.unavailable?"예약 음원이 없습니다. 신청을 취소한 뒤 다시 추가하세요.":
                info.extraction_failed?"지문 생성 실패로 중복 여부를 확인하지 못했습니다. 별도 등록 시 지문이 누락될 수 있습니다.":
                info.incomplete?"일부 지문 비교가 불완전합니다. 보관곡을 확인한 뒤 선택해 주세요.":
                info.candidates.length?"같은 녹음인지 들어보세요. 라이브나 커버 등 다른 버전은 별도로 등록할 수 있습니다.":
                "다시 비교한 결과 일치하는 후보가 없습니다. 별도로 등록할 수 있습니다.";
        }catch(e){if(this.request===row)this.message.textContent=e.message||"신청 현황에서 다시 열어 주세요."}
    }
    async save(decision,candidate){
        const view=this.view;
        if(this.saving||!this.request)return;
        if(view.provider.busy||view.queueWriteBusy||view.panelWriteBusy||view.addWriteBusy||view.panelRefreshBusy){
            this.message.textContent="목록 갱신 중입니다. 잠시 후 다시 눌러 주세요.";return;
        }
        this.stop();this.saving=true;view.panelWriteBusy=true;
        this.dialog.querySelectorAll("button").forEach(b=>b.disabled=true);
        this.message.textContent="파일과 신청 상태를 다시 확인하고 있습니다…";
        try{
            const {state,response}=await view.provider.decideReview(this.request.request_id,
                {decision,candidate_song_id:candidate,revision:this.info.revision});
            view.panelMessage=decision==="same"?(response.added?"보관곡을 추가했습니다.":"기존 보관곡에 연결했습니다."):
                decision==="different"?"별도 음원 등록을 시작했습니다.":"신청을 취소했습니다.";
            view.applyServerState(state);
            this.dialog.close();
        }catch(error){
            this.message.textContent=error.message||"신청 현황을 다시 확인하세요.";
            if(error.committed||error.outcomeUnknown){view.panelUncertain=true;view.addUncertain=true}
            this.later.disabled=false;
        }finally{
            this.saving=false;view.panelWriteBusy=false;
            if($("modal").open&&view.panel==="requests")view.renderPanel();
            view.scheduleStatusRefresh(true);
        }
    }
}
