// Native streaming import for unpublished IMDb SQLite snapshots only.
// Input: one gzip TSV on stdin. Exact SQLite checks decide all retained rows.
#include <sqlite3.h>
#include <zlib.h>
#include <unistd.h>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

using S = std::string_view;
using Clock = std::chrono::steady_clock;
static void check(int rc, sqlite3* db) {
    if (rc != SQLITE_OK) throw std::runtime_error(sqlite3_errmsg(db));
}
struct DB {
    sqlite3* p = nullptr;
    explicit DB(const char* path) {
        int rc = sqlite3_open_v2(path, &p, SQLITE_OPEN_READWRITE, nullptr);
        if (rc != SQLITE_OK) {
            std::string msg = p ? sqlite3_errmsg(p) : "open failed";
            if (p) sqlite3_close(p);
            throw std::runtime_error(msg);
        }
    }
    ~DB() { sqlite3_close(p); }
    void exec(const char* sql) { check(sqlite3_exec(p, sql, nullptr, nullptr, nullptr), p); }
};
struct Stmt {
    sqlite3* db; sqlite3_stmt* p = nullptr;
    Stmt(DB& d, const char* sql): db(d.p) { check(sqlite3_prepare_v2(db, sql, -1, &p, nullptr), db); }
    ~Stmt() { sqlite3_finalize(p); }
    void txt(int i, S s) { check(sqlite3_bind_text(p,i,s.data(),static_cast<int>(s.size()),SQLITE_TRANSIENT),db); }
    void integer(int i, int v) { check(sqlite3_bind_int(p,i,v),db); }
    void real(int i,double v) { check(sqlite3_bind_double(p,i,v),db); }
    void nil(int i) { check(sqlite3_bind_null(p,i),db); }
    bool row() {
        int rc=sqlite3_step(p);
        if(rc==SQLITE_ROW) return true;
        if(rc==SQLITE_DONE) return false;
        throw std::runtime_error(sqlite3_errmsg(db));
    }
    void run() {
        if(row()) throw std::runtime_error("unexpected SQL row");
        check(sqlite3_reset(p),db);
        check(sqlite3_clear_bindings(p),db);
    }
    S text(int i) { return S(reinterpret_cast<const char*>(sqlite3_column_text(p,i)),sqlite3_column_bytes(p,i)); }
    int num(int i) { return sqlite3_column_int(p,i); }
};
static bool id(S s) {
    if(s.size()<3 || s.substr(0,2)!="tt") return false;
    for(char c:s.substr(2)) if(c<'0'||c>'9') return false;
    return true;
}
static int positive(S s) {
    if(s.empty()||s.size()>8) return 0;
    int n=0;
    for(char c:s) { if(c<'0'||c>'9') return 0; n=n*10+c-'0'; }
    return n;
}
static bool utf8(S s) {
    for(size_t i=0;i<s.size();) {
        unsigned c=static_cast<unsigned char>(s[i++]);
        if(c<128) { if(c==0) return false; continue; }
        unsigned n=0, value=0, min=0;
        if(c>=0xc2&&c<=0xdf){n=1;value=c&31;min=0x80;}
        else if(c>=0xe0&&c<=0xef){n=2;value=c&15;min=0x800;}
        else if(c>=0xf0&&c<=0xf4){n=3;value=c&7;min=0x10000;}
        else return false;
        if(i+n>s.size()) return false;
        while(n--){unsigned k=static_cast<unsigned char>(s[i++]);if((k&0xc0)!=0x80)return false;value=(value<<6)|(k&63);}
        if(value<min||value>0x10ffff||(value>=0xd800&&value<=0xdfff))return false;
    }
    return true;
}
static uint64_t hash_id(S s) {
    uint64_t h=14695981039346656037ULL;
    for(unsigned char c:s) {h^=c;h*=1099511628211ULL;}
    return h;
}
static uint64_t mix(uint64_t h) {
    h^=h>>30;h*=0xbf58476d1ce4e5b9ULL;h^=h>>27;h*=0x94d049bb133111ebULL;return h^(h>>31);
}
static uint64_t hash_pair(S s,int season,int ep) {
    return mix(hash_id(s)^mix((uint64_t(season)<<32)|uint32_t(ep)));
}
struct Bloom {
    std::vector<unsigned char> bits;
    uint64_t mask;
    explicit Bloom(int power):bits((size_t(1)<<power)/8),mask((uint64_t(1)<<power)-1){}
    void add(uint64_t k) {uint64_t h=mix(k);for(uint64_t p:{h&mask,(h>>32)&mask})bits[p>>3]|=1u<<(p&7);}
    bool has(uint64_t k) const {uint64_t h=mix(k);for(uint64_t p:{h&mask,(h>>32)&mask})if(!(bits[p>>3]&(1u<<(p&7))))return false;return true;}
};
struct Gzip {
    gzFile p;
    Gzip():p(gzdopen(dup(STDIN_FILENO),"rb")) {if(!p)throw std::runtime_error("gzip open failed");gzbuffer(p,256*1024);}
    ~Gzip(){if(p)gzclose(p);}
    template<class F> void each(F fn) {
        std::array<char,256*1024> buf{};
        std::string pending;
        for(;;){
            int n=gzread(p,buf.data(),buf.size());
            if(n<0)throw std::runtime_error("gzip read failed");
            if(n==0)break;
            S chunk(buf.data(),n);
            size_t pos=0;
            while(pos<chunk.size()){
                size_t end=chunk.find('\n',pos);
                if(end==S::npos){pending.append(chunk.substr(pos));break;}
                S line=chunk.substr(pos,end-pos);
                if(!pending.empty()){pending.append(line);fn(S(pending));pending.clear();}
                else fn(line);
                pos=end+1;
            }
            if(pending.size()>4*1024*1024)throw std::runtime_error("oversize TSV line");
        }
        int err=0;gzerror(p,&err);
        if(err!=Z_OK&&err!=Z_STREAM_END)throw std::runtime_error("incomplete gzip");
        if(!pending.empty())fn(S(pending));
        int rc=gzclose(p);p=nullptr;if(rc!=Z_OK)throw std::runtime_error("gzip close failed");
    }
};
static int fields(S line,std::array<S,32>& out){
    if(!line.empty()&&line.back()=='\r')line.remove_suffix(1);
    int n=0;
    for(;;){
        if(n==int(out.size()))throw std::runtime_error("too many TSV fields");
        auto pos=line.find('\t');out[n++]=line.substr(0,pos);
        if(pos==S::npos)return n;
        line.remove_prefix(pos+1);
    }
}
static int col(const std::array<S,32>& h,int n,S key){
    for(int i=0;i<n;i++)if(h[i]==key)return i;
    throw std::runtime_error("missing TSV column: "+std::string(key));
}
static void nullable(Stmt& q,int i,S s){
    if(s=="\\N")q.nil(i);else{if(!utf8(s))throw std::runtime_error("invalid UTF-8 title");q.txt(i,s);}
}
int main(int argc,char** argv){
    try{
        if(argc!=3)throw std::runtime_error("usage: imdb-native PHASE UNPUBLISHED_DB");
        S mode=argv[1];
        bool rating=mode=="ratings", first=mode=="rated", second=mode=="siblings", title=mode=="titles";
        if(!rating&&!first&&!second&&!title)throw std::runtime_error("invalid phase");
        DB db(argv[2]);
        db.exec("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA temp_store=FILE; PRAGMA cache_size=-16384");
        Bloom filter(second||title?24:25);
        if(first){
            Stmt q(db,"SELECT id FROM raw_ratings");while(q.row())filter.add(hash_id(q.text(0)));
        }else if(second){
            Stmt q(db,"SELECT parent_id,season,episode FROM rated_pairs");while(q.row())filter.add(hash_pair(q.text(0),q.num(1),q.num(2)));
        }else if(title){
            Stmt q(db,"SELECT episode_id FROM episodes WHERE rating IS NOT NULL");while(q.row())filter.add(hash_id(q.text(0)));
        }
        const char* sql=rating?"INSERT INTO raw_ratings VALUES (?,?,?)":
            first?"INSERT INTO episodes(episode_id,parent_id,season,episode,rating,votes) SELECT ?,?,?,?,rating,votes FROM raw_ratings WHERE id=?":
            second?"INSERT INTO episodes(episode_id,parent_id,season,episode) SELECT ?,?,?,? WHERE EXISTS (SELECT 1 FROM rated_pairs WHERE parent_id=? AND season=? AND episode=?) AND NOT EXISTS (SELECT 1 FROM raw_ratings WHERE id=?)":
            "UPDATE episodes SET title=?,original_title=?,year=? WHERE episode_id=? AND rating IS NOT NULL";
        Stmt q(db,sql);
        db.exec("BEGIN");
        auto start=Clock::now();
        long long count=0,candidates=0,lines=0;
        int cols=0,a=0,b=0,c=0,d=0,e=0;
        Gzip input;
        input.each([&](S line){
            std::array<S,32> v{};
            int n=fields(line,v);
            if(!cols){
                cols=n;a=col(v,n,"tconst");
                if(rating){b=col(v,n,"averageRating");c=col(v,n,"numVotes");}
                else if(title){b=col(v,n,"titleType");c=col(v,n,"primaryTitle");d=col(v,n,"originalTitle");e=col(v,n,"startYear");}
                else{b=col(v,n,"parentTconst");c=col(v,n,"seasonNumber");d=col(v,n,"episodeNumber");}
                return;
            }
            if(n!=cols)throw std::runtime_error("malformed TSV row");
            ++lines;
            if(lines%1000000==0)std::cerr<<mode<<" progress lines="<<lines<<" seconds="<<std::chrono::duration<double>(Clock::now()-start).count()<<std::endl;
            S ident=v[a];
            if(rating){
                if(!id(ident))return;
                int votes=positive(v[c]);if(!votes)return;
                std::string x(v[b]);char* end=nullptr;
                double value=std::strtod(x.c_str(),&end);
                if(end!=x.c_str()+x.size()||end==x.c_str()||!std::isfinite(value)||value<=0||value>10)return;
                ++count;
                q.txt(1,ident);q.real(2,value);q.integer(3,votes);q.run();
            }else if(title){
                if(v[b]!="tvEpisode"||!id(ident))return;
                ++count;
                if(!filter.has(hash_id(ident)))return;
                ++candidates;
                nullable(q,1,v[c]);nullable(q,2,v[d]);
                int year=positive(v[e]);if(year<1800||year>2200)q.nil(3);else q.integer(3,year);
                q.txt(4,ident);q.run();
            }else{
                S parent=v[b];int season=positive(v[c]),ep=positive(v[d]);
                if(!season||!ep||!id(ident)||!id(parent)||ident==parent)return;
                ++count;
                if(first?!filter.has(hash_id(ident)):!filter.has(hash_pair(parent,season,ep)))return;
                ++candidates;
                q.txt(1,ident);q.txt(2,parent);q.integer(3,season);q.integer(4,ep);
                if(first)q.txt(5,ident);
                else{q.txt(5,parent);q.integer(6,season);q.integer(7,ep);q.txt(8,ident);}
                q.run();
            }
        });
        if(!cols)throw std::runtime_error("empty TSV");
        db.exec("COMMIT");
        std::cerr<<mode<<" rows="<<count<<" candidates="<<candidates<<" seconds="<<std::chrono::duration<double>(Clock::now()-start).count()<<std::endl;
        std::cout<<count<<"\n";
        return 0;
    }catch(const std::exception& e){std::cerr<<"native import failed: "<<e.what()<<std::endl;return 1;}
}
