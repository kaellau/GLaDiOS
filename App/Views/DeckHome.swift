import SwiftUI

struct DeckHome: View {
    @Environment(DeckHub.self) private var hub
    @Environment(DeckNavigation.self) private var nav
    @EnvironmentObject private var store: BCDStore
    @EnvironmentObject private var focus: BCDFocus
    @Environment(\.accessibilityReduceMotion) private var reduce
    @Environment(\.deck) private var m

    private var pick: DeckItem? {
        hub.carousel.first { $0.id == nav.spotlight } ?? hub.carousel.first
    }
    private var showsAllFavorites: Bool {
        !hub.favorites.isEmpty && hub.collections.favorites.count > hub.favorites.count
    }

    var body: some View {
        content.onChange(of:focus.layerOpen,initial:true) { _,open in
            if !open { restoreCardFocus() }
        }
    }

    @ViewBuilder private var content: some View {
        if let current = pick {
            ScrollViewReader { page in
                ScrollView(.vertical) {
                    VStack(alignment:.leading,spacing:0) {
                        DeckHero(item:current)
                            .frame(minHeight:heroHeight + m.headerHeight,alignment:.bottom)
                            .id("deck.spotlight")
                        DeckRail(title: hub.ready.isEmpty ? deckText("我的游戏", "My Games") : deckText("继续游玩", "Continue Playing"),
                                 games:hub.carousel,selected:current.id,featured:true)
                        DeckLibraryShortcut()
                            .padding(.horizontal,m.margin).padding(.top,17).padding(.bottom,10)
                        if !store.downloads.isEmpty {
                            DeckDownloadShortcut()
                                .padding(.top,18).padding(.horizontal,m.margin)
                        }
                        if !hub.favorites.isEmpty {
                            DeckRail(title:deckText("收藏", "Favorites"),games:hub.favorites,more:showsAllFavorites ? { nav.library(hub,.pinned) } : nil)
                                .padding(.top,18)
                        }
                    }
                }
                .scrollIndicators(.hidden)
                .onScrollGeometryChange(for:Bool.self) { $0.contentOffset.y + $0.contentInsets.top > 12 } action:{ _,past in
                    nav.scrolledHome=past
                }
                .onScrollPhaseChange { _,phase in if phase == .interacting { focus.touched() } }
                .onChange(of:focus.focused) { _, id in
                    guard let id, focus.controllerActive, !focus.layerOpen else { return }
                    if id.hasPrefix("home.recent.") {
                        nav.spotlight=String(id.dropFirst("home.recent.".count))
                    }
                    if id.hasPrefix("home.recent.") || id.hasPrefix("home.continue.") {
                        withAnimation(reduce ? nil : DeckInk.quick) { page.scrollTo("deck.spotlight",anchor:.top) }
                    } else if id.hasPrefix("home.") {
                        withAnimation(reduce ? nil : DeckInk.quick) { page.scrollTo(id,anchor:.center) }
                    }
                }
            }
        } else {
            DeckWelcome().padding(.top,m.headerHeight)
        }
    }

    // A dismissed layer restores the old ID. Offscreen cards can still belong
    // to a lazy rail even when they have no registered action yet.
    private func restoreCardFocus() {
        guard focus.controllerActive, focus.ownsRoot("home."),
              let id=focus.focused, id.hasPrefix("home.") else { return }
        let welcome = id == "home.accounts" || id == "home.import"
        guard let current=pick else {
            if !welcome { focus.focused="home.accounts" }
            return
        }
        let favorite="home.favorites.", recent="home.recent.", primary="home.continue."
        if welcome {
            focus.focused=primary+current.id
        } else if id == "home.downloads" && store.downloads.isEmpty {
            focus.focused="home.library"
        } else if id == "home.allFavorites" || id.hasPrefix(favorite) {
            let visible = id == "home.allFavorites" ? showsAllFavorites : hub.favorites.contains { favorite+$0.id == id }
            guard !visible else { return }
            focus.focused=hub.favorites.first.map { favorite+$0.id } ?? "home.library"
        } else if id.hasPrefix(recent) {
            guard !hub.carousel.contains(where: { recent+$0.id == id }) else { return }
            focus.focused=recent+current.id
        } else if id.hasPrefix(primary) && id != primary+current.id {
            focus.focused=primary+current.id
        }
    }

    private var heroHeight: CGFloat {
        if m.compact { return max(104,min(207, m.height*0.381)) }
        if m.upright { return max(207,min(360, m.height*0.406)) }
        return min(max(218,m.height*0.474),480)
    }
}

/// Cards and artwork have independent lifetimes. A transfer update changes
/// its badge without replacing the hero or restarting its image task.
private struct DeckHero: View {
    let item: DeckItem
    @Environment(DeckNavigation.self) private var nav
    @Environment(DeckHub.self) private var hub
    @EnvironmentObject private var store: BCDStore
    @Environment(\.deck) private var m
    @Environment(\.accessibilityReduceMotion) private var reduce
    @Environment(\.bcdMenu) private var menu
    var game: BCDGame { item.game }
    var canPlay: Bool {
        if hub.conflicts.contains(game.id) { return false }
        if case .ready = game.state { return true }
        return false
    }
    var action: String {
        if hub.conflicts.contains(game.id) { return deckText("检查云存档", "Check Cloud Saves") }
        if case .notInstalled = game.state { return deckText("查看游戏", "View Game") }
        if game.catalogAvailability == .queued { return deckText("查看下载", "View Download") }
        #if !IDECK_PREVIEW
        if canPlay,let id=game.deckSteamID,
           let installed=SteamGamesModel.shared.games.first(where:{ $0.id==id }),!installed.deckMacReady,
           DeckMacPorts.installed(installed,owned:SteamOwnedLibrary.shared.game(id)) {
            return deckText("尝试运行", "Try Running")
        }
        #endif
        return canPlay ? (game.isWindowsDesktop ? deckText("进入桌面", "Open Desktop") : deckText("开始游戏", "Play")) : deckText("游戏详情", "Game Details")
    }
    private func primary() {
        if game.catalogAvailability == .queued { nav.tab = .downloads }
        else if game.isWindowsDesktop && store.windowsRunning { store.showWindows?() }
        else if canPlay { store.actions?.play(game) }
        else { nav.opened=game }
    }

    var body: some View {
        VStack(alignment:.leading,spacing: m.compact ? 6 : 11) {
            Spacer(minLength:m.upright ? 85 : (m.compact ? 5 : 18))
            if !m.compact {
                HStack(spacing:8) {
                    Text(verbatim:game.deckSource.uppercased()).tracking(1.4).foregroundStyle(.white.opacity(0.87))
                    if !game.isWindowsDesktop {
                        Text("·").foregroundStyle(DeckInk.muted).accessibilityHidden(true)
                        Text(verbatim:game.deckState).foregroundStyle(game.deckStatusColor)
                    }
                    if hub.collections.favorites.contains(game.id) {
                        Image(systemName:"star.fill").foregroundStyle(DeckInk.active)
                    }
                }.font(.caption.weight(.bold))
            }
            Text(verbatim:game.title)
                .font(.system(size:m.compact ? 27 : m.upright ? 32 : min(56,m.width*0.043),weight:.bold))
                .lineLimit(2).minimumScaleFactor(0.70)
                .frame(maxWidth:m.upright ? .infinity : m.width*0.60,alignment:.leading)
                .shadow(color:.black.opacity(0.56),radius:7,y:3)
                .contentTransition(.opacity)
                .accessibilityAddTraits(.isHeader)
            gameSummary
            let layout=m.stackActions ? AnyLayout(VStackLayout(alignment:.leading,spacing:10)) : AnyLayout(HStackLayout(spacing:m.upright ? 9 : 12))
            layout {
                DeckAction(name:action,symbol:canPlay ? "play.fill" : "arrow.right",
                           tone:canPlay ? .play : .primary,small:m.compact,fill:m.stackActions,floating:true,action:primary)
                    .bcdFocusable("home.continue."+game.id,cornerRadius:m.compact ? 19 : 24, action:primary)
                    .accessibilityIdentifier("spotlight.primary")
                HStack(spacing:m.upright ? 9 : 12) {
                    if canPlay {
                        DeckAction(name:deckText("详情", "Details"),symbol:"info.circle",tone:.subdued,small:m.compact,fill:m.stackActions,floating:true) {
                            nav.opened=game
                        }.bcdFocusable("home.details",cornerRadius:m.compact ? 19 : 24) { nav.opened=game }
                    }
                    DeckIcon(symbol:"ellipsis",label:deckText("游戏菜单", "Game Menu"),size:m.compact ? 44 : 48) {
                        menu?.showCard(game.id)
                    }.deckControlGroup().bcdFocusable("home.more",cornerRadius:22) { menu?.showCard(game.id) }
                }
                .id(item.id)
            }
            .padding(.top,m.compact ? 4 : 9)
            if let id = game.deckSteamID, DeckLaunchProfile.supported(id) {
                DeckLaunchWatch(steamID:id,compact:m.compact)
            }
        }
        .padding(.horizontal,m.margin).padding(.bottom,m.compact ? 13 : 23)
        .padding(.top,m.headerHeight)
        .frame(maxWidth:.infinity,maxHeight:.infinity,alignment:.bottomLeading)
        .background {
            ZStack {
                DeckInk.base
                BCDGameArt(game:game,kind:.hero,showTitle:false)
                    .id(game.id)
                    .transition(.opacity)
                    .accessibilityHidden(true)
            }
            .animation(reduce ? nil : .easeInOut(duration:0.31),value:game.id)
            .overlay {
                LinearGradient(stops:[
                    .init(color: DeckInk.base.opacity(m.upright ? 0.30 : 0.90), location:0),
                    .init(color: DeckInk.base.opacity(m.upright ? 0.04 : 0.45), location:0.45),
                    .init(color: .clear,location:1)
                ],startPoint:.leading,endPoint:.trailing)
            }
            .overlay {
                LinearGradient(stops:[
                    .init(color: DeckInk.base.opacity(0.13),location:0),
                    .init(color: DeckInk.base.opacity(m.upright ? 0.52 : 0.04),location:0.48),
                    .init(color: DeckInk.base,location:1)
                ],startPoint:.top,endPoint:.bottom)
            }
        }
        .animation(reduce ? nil : .easeOut(duration:0.18),value:game.id)
    }
    @ViewBuilder private var gameSummary: some View {
        #if !IDECK_PREVIEW && canImport(UIKit)
        if game.deckSteamID == 4530370, game.state.isInstalled {
            let badge = DeckFM27CloudBadge(lastPlayed: game.lastPlayed)
            if m.compact {
                badge
            } else {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 12) {
                        playHistory
                        badge
                    }.fixedSize(horizontal: true, vertical: false)
                    VStack(alignment: .leading, spacing: 5) {
                        playHistory
                        badge
                    }
                }
            }
        } else if !m.compact {
            playHistory
        }
        #else
        if !m.compact { playHistory }
        #endif
    }

    private var playHistory: some View {
        let layout=m.stackActions ? AnyLayout(VStackLayout(alignment:.leading,spacing:4)) : AnyLayout(HStackLayout(spacing:12))
        return layout {
            if game.minutesPlayed>0 {
                Label(DeckInk.time(game.minutesPlayed),systemImage:"clock")
            }
            if let last = game.lastPlayed {
                Text(verbatim: deckText("上次游玩 ", "Last played ") + DeckInk.since(last))
            } else if let size=game.size,size>0 {
                Label(BCDFormat.bytes(size),systemImage:"internaldrive")
            } else if game.minutesPlayed==0 {
                Text(verbatim:game.thirtyTwoBit ? deckText("Windows · 32 位", "Windows · 32-bit") : deckText("Windows · 64 位", "Windows · 64-bit"))
            }
        }.lineLimit(m.accessibility ? nil : 1).font(.subheadline.weight(.medium)).foregroundStyle(.white.opacity(0.88))
            .fixedSize(horizontal:false,vertical:true)
    }
}

private struct DeckRail: View {
    let title: String
    let games: [DeckItem]
    var selected: String?
    var featured = false
    var more: (() -> Void)? = nil
    @Environment(DeckNavigation.self) private var nav
    @Environment(\.deck) private var m
    @EnvironmentObject private var focus: BCDFocus
    @Environment(\.accessibilityReduceMotion) private var reduce
    @State private var owner = UUID()
    private var prefix: String { featured ? "home.recent." : "home.favorites." }
    private var card: CGFloat {
        if m.upright { return min(156,m.width * 0.333) }
        return m.compact ? min(112,max(67,(m.height - m.bar - 72 - max(104,min(207,m.height*0.381))) / 1.5)) : min(194,max(125,m.width*0.142))
    }

    var body: some View {
        VStack(alignment:.leading,spacing:3) {
            let heading = m.accessibility ? AnyLayout(VStackLayout(alignment: .leading, spacing: 5))
                                          : AnyLayout(HStackLayout())
            heading {
                DeckHeading(text:title)
                if let more {
                    Button(action:more) {
                        Label(deckText("查看全部收藏", "See All Favorites"),systemImage:"star").font(.subheadline.weight(.medium))
                            .padding(.horizontal,8).frame(minHeight:44)
                    }.bcdFocusable("home.allFavorites",action:more).id("home.allFavorites")
                }
            }.padding(.horizontal,m.margin)
            ScrollViewReader { reader in
                ScrollView(.horizontal) {
                    LazyHStack(alignment:.top,spacing:m.gap) {
                        ForEach(games) { item in
                            let id=prefix+item.id
                            DeckPoster(item:item,current:item.id==selected,compact:true,identifier:id) {
                                if !featured || nav.spotlight == item.id || selected == item.id {
                                    nav.opened=item.game
                                } else {
                                    nav.spotlight=item.id
                                }
                            }
                            .frame(width:card)
                            .id(id)
                        }
                    }
                    .scrollTargetLayout()
                    .padding(.vertical,7)
                }
                .frame(height:card*1.5+14)
                .contentMargins(.horizontal,m.margin,for:.scrollContent)
                .scrollIndicators(.hidden)
                .scrollTargetBehavior(.viewAligned)
                .onChange(of:selected) { _,value in
                    if let value {
                        withAnimation(reduce ? nil : DeckInk.spring) { reader.scrollTo(prefix+value) }
                    }
                }
                .onChange(of:focus.focused) { _,id in
                    guard let id, id.hasPrefix(prefix),focus.controllerActive else{return}
                    withAnimation(reduce ? nil : DeckInk.quick) { reader.scrollTo(id) }
                }
            }
        }
        .onAppear { connect() }
        .onChange(of:games.map(\.id)) { _,_ in connect() }
        .onDisappear { focus.removeNavigator(prefix,owner:owner) }
    }
    private func connect() {
        let keys = games.map { prefix+$0.id }
        focus.setNavigator(prefix, owner:owner) { [weak focus] direction in
            guard let focus, let id=focus.focused, let current=keys.firstIndex(of:id) else { return false }
            switch direction {
            case .left,.right:
                let index=max(0,min(keys.count-1,current + (direction == .left ? -1 : 1)))
                if index != current { focus.focused=keys[index] }
                return true
            default: return false
            }
        }
    }
}

struct DeckPoster: View {
    let item: DeckItem
    var current = false
    var compact = false
    var showSize = false
    let identifier: String
    let activate: () -> Void
    @Environment(\.bcdMenu) private var menu
    @Environment(DeckHub.self) private var hub
    @Environment(DeckNavigation.self) private var nav
    @Environment(\.accessibilityReduceMotion) private var reduce
    @EnvironmentObject private var focus: BCDFocus
    private var game: BCDGame { item.game }
    private var starred: Bool { hub.collections.favorites.contains(item.id) }
    var body: some View {
        let status = game.libraryStatus(showSize:showSize)
        BCDGameButton(gameID:item.id,tap:activate) {
            VStack(alignment:.leading,spacing:8) {
                Color.clear.aspectRatio(2/3,contentMode:.fit)
                    .overlay { BCDGameArt(game:game).accessibilityHidden(true) }
                    .overlay(alignment:.bottomLeading) { badge }
                    .overlay(alignment:.topTrailing) {
                        if starred {
                            Image(systemName:"star.fill").font(.caption.weight(.bold)).foregroundStyle(DeckInk.active)
                                .padding(6).background(.black.opacity(0.63),in:Circle()).padding(7)
                        }
                    }
                    .clipShape(RoundedRectangle(cornerRadius:13,style:.continuous))
                    .overlay {
                        let shape=RoundedRectangle(cornerRadius:13,style:.continuous)
                        shape.strokeBorder(.white.opacity(0.13),lineWidth:0.6)
                        if current && !focus.controllerActive {
                            shape.inset(by:-3).stroke(DeckInk.active,lineWidth:2.5)
                                .shadow(color:DeckInk.active.opacity(0.34),radius:5)
                        }
                    }
                    .animation(reduce ? nil : DeckInk.quick,value:current)
                if !compact {
                    VStack(alignment:.leading,spacing:4) {
                        DeckLongTitle(text:game.title,active:focus.controllerActive && focus.focused == identifier)
                            .font(.subheadline.weight(.semibold)).foregroundStyle(.white)
                        ViewThatFits(in: .horizontal) {
                            Text(verbatim: game.deckSource + " · " + status)
                                .fixedSize(horizontal: true, vertical: false)
                            VStack(alignment: .leading, spacing: 1) {
                                Text(verbatim: game.deckSource)
                                Text(verbatim: status)
                            }
                        }
                        .font(.caption)
                        .foregroundStyle(DeckInk.muted)
                        .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }.contentShape(Rectangle())
        }
        .bcdFocusable(identifier,cornerRadius:11,action:activate)
        .accessibilityElement(children:.ignore)
        .accessibilityAddTraits(.isButton)
        .accessibilityAction(.default) { activate() }
        .accessibilityLabel(Text(verbatim:game.title))
        .accessibilityValue(Text(verbatim: game.deckSource + ", " + status))
        .accessibilityIdentifier(identifier)
        .accessibilityAction(named:Text(deckText("游戏菜单", "Game Menu"))) { menu?.showCard(item.id) }
        .accessibilityAction(named:Text(starred ? deckText("取消收藏", "Remove from Favorites") : deckText("加入收藏", "Add to Favorites"))) {
            hub.changeCollections { $0.toggle(item.id) }
        }
        .accessibilityAction(named:Text(deckText("管理合集", "Manage Collections"))) { nav.arrange=game }
    }
    @ViewBuilder private var badge: some View {
        if hub.conflicts.contains(item.id) || game.catalogAvailability != .cloud {
            let differing=hub.conflicts.contains(item.id)
            Image(systemName:differing ? "icloud.slash.fill" : game.deckStatusSymbol)
                .font(.system(size:13,weight:.semibold))
                .foregroundStyle(differing ? DeckInk.warning : game.deckStatusColor)
                .padding(5).background(DeckInk.base.opacity(0.86),in:Circle())
                .padding(7)
        }
    }
}

private struct DeckWelcome: View {
    @EnvironmentObject private var store: BCDStore
    @Environment(DeckNavigation.self) private var nav
    var body: some View {
        ScrollView {
            VStack(spacing:22) {
                DeckMark().frame(width:70,height:70).accessibilityHidden(true)
                DeckBlank(title:deckText("从游戏库开始", "Start Your Library"),note:deckText("连接商店账号，同步已拥有的游戏。也可以从「文件」导入本地 Windows 游戏。",
                        "Connect a store account to sync games you own, or import a local Windows game from Files."),symbol:"gamecontroller")
                DeckAction(name:deckText("连接商店账号", "Connect a Store Account"),symbol:"person.crop.circle") { nav.open(.accounts) }
                    .bcdFocusable("home.accounts"){nav.open(.accounts)}
                DeckAction(name:deckText("导入本地游戏", "Import Local Game"),symbol:"folder",tone:.subdued) { store.actions?.addGameFromFiles() }
                    .bcdFocusable("home.import"){store.actions?.addGameFromFiles()}
            }.frame(maxWidth:.infinity).padding(.vertical,42)
        }
    }
}

private struct DeckLibraryShortcut: View {
    @Environment(DeckHub.self) private var hub
    @Environment(DeckNavigation.self) private var nav
    @Environment(\.deck) private var m
    var body: some View {
        Button { nav.library(hub) } label: {
            HStack(spacing:14) {
                Image(systemName:"books.vertical").font(.title2).foregroundStyle(DeckInk.active)
                let layout=m.stackActions ? AnyLayout(VStackLayout(alignment:.leading,spacing:4)) : AnyLayout(HStackLayout())
                layout {
                    Text(deckText("全部游戏", "All Games")).font(.headline)
                    if !m.stackActions { Spacer() }
                    Text(deckText("\(hub.installed) 已安装 · \(hub.total) 款", "\(hub.installed) installed · \(hub.total) total")).font(.subheadline).foregroundStyle(DeckInk.muted)
                }.frame(maxWidth:.infinity,alignment:.leading)
                Image(systemName:"chevron.right").font(.footnote.bold())
            }.padding(17).background(DeckInk.inset,in:RoundedRectangle(cornerRadius:13))
        }.buttonStyle(DeckPress()).bcdFocusable("home.library"){ nav.library(hub) }.id("home.library")
    }
}
